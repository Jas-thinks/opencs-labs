"""AutogradeService: specs, verification, runs and grade policy."""

from __future__ import annotations

import ast
import datetime as dt
import hashlib
import json
import re
import shutil
import tempfile
import uuid
from pathlib import Path

from sqlalchemy import func, select, update

from app.autograde import reference as reference_mod
from app.autograde import sandbox as sandbox_mod
from app.autograde import scoring, spec as spec_mod, staging as staging_mod
from app.autograde.models import AutogradeRun, AutogradeSpec
from app.autograde.policy import apply_grade_policy
from app.core.config import settings
from app.core.errors import Conflict, Forbidden, NotFound
from app.core.jobs import enqueue
from app.core.time import now_utc
from app.courses.permissions import require_course_staff
from app.db.base import utcnow
from app.grading.models import Assignment, Rubric, Submission, SubmissionGrade
from app.notebooks.models import Notebook, NotebookVersion
from app.notebooks.versions import NotebookVersionService
from app.users.models import User

SYSTEM_EMAIL = "autograder@opencs.local"
SECTION_RE = re.compile(
    r"^\s*(?:#{1,6}\s*)?(?:Q|Question|Exercise|Task|Problem|Part)\s*[-.:#]?\s*(\d+[a-z]?)",
    re.I | re.M,
)


def _uuid(value):
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError):
        raise NotFound("assignment", str(value))


def _source(cell) -> str:
    value = cell.get("source")
    if isinstance(value, list):
        return "".join(str(part) for part in value)
    return str(value or "")


def code_hashes(document: dict) -> list[str]:
    hashes = []
    for cell in document.get("cells") or []:
        if cell.get("cell_type") != "code":
            continue
        hashes.append(hashlib.sha256(_source(cell).strip().encode("utf-8")).hexdigest())
    return hashes


class AutogradeService:
    def __init__(self, db) -> None:
        self.db = db

    # -- helpers ---------------------------------------------------------
    def _system_user(self) -> User:
        user = self.db.scalar(select(User).where(User.email == SYSTEM_EMAIL))
        if user is None:
            user = User(
                email=SYSTEM_EMAIL, display_name="Autograder", role="system",
                hub_username="autograder-system", is_active=False, password_hash=None,
            )
            self.db.add(user)
            self.db.flush()
        return user

    def _assignment(self, user, assignment_id) -> Assignment:
        assignment = self.db.get(Assignment, _uuid(assignment_id))
        if assignment is None:
            raise NotFound("assignment", str(assignment_id))
        require_course_staff(self.db, user, assignment.course_id)
        return assignment

    def _rubric(self, assignment: Assignment) -> Rubric | None:
        return self.db.scalar(select(Rubric).where(Rubric.assignment_id == assignment.id))

    def _active_spec(self, assignment: Assignment) -> AutogradeSpec | None:
        if assignment.autograde_spec_id is None:
            return None
        return self.db.get(AutogradeSpec, assignment.autograde_spec_id)

    def _latest_draft(self, assignment_id) -> AutogradeSpec | None:
        return self.db.scalar(
            select(AutogradeSpec)
            .where(AutogradeSpec.assignment_id == assignment_id,
                   AutogradeSpec.status == "draft")
            .order_by(AutogradeSpec.version.desc())
            .limit(1)
        )

    def _datasets(self) -> set[str]:
        from app.datasets.models import Dataset, DatasetVersion

        rows = self.db.execute(
            select(Dataset.slug, DatasetVersion.version)
            .join(DatasetVersion, DatasetVersion.dataset_id == Dataset.id)
            .where(Dataset.is_published.is_(True))
        )
        return {f"{slug}/v{version}" for slug, version in rows}

    # -- spec management -------------------------------------------------
    def get_spec(self, user, assignment_id) -> dict:
        assignment = self._assignment(user, assignment_id)
        active = self._active_spec(assignment)
        draft = self._latest_draft(assignment.id)
        rubric = self._rubric(assignment)
        stale = False
        reasons: list[str] = []
        if active is not None and rubric is not None:
            keys = {c.key for c in rubric.criteria}
            reasons = spec_mod.spec_is_stale(active.spec, keys)
            stale = bool(reasons)
        solution = None
        spec_row = draft or active
        if spec_row is not None and spec_row.solution_version_id:
            version = self.db.get(NotebookVersion, spec_row.solution_version_id)
            if version is not None:
                solution = {"version_id": str(version.id), "version_number": version.version_number}
        return {
            "mode": assignment.autograde_mode,
            "active": _spec_out(active) if active else None,
            "draft": _spec_out(draft) if draft else None,
            "stale": stale,
            "stale_reasons": reasons,
            "solution": solution,
        }

    def save_spec(self, user, assignment_id, payload: dict) -> dict:
        assignment = self._assignment(user, assignment_id)
        body = payload.get("spec") or payload
        rubric = self._rubric(assignment)
        rubric_keys = {c.key for c in rubric.criteria} if rubric else set()
        spec_mod.validate_spec(body, rubric_keys=rubric_keys, dataset_slugs=self._datasets())
        version = (self.db.scalar(
            select(func.max(AutogradeSpec.version))
            .where(AutogradeSpec.assignment_id == assignment.id)) or 0) + 1
        solution_version_id = payload.get("solution_version_id")
        row = AutogradeSpec(
            assignment_id=assignment.id, version=version, status="draft", spec=body,
            solution_version_id=_uuid(solution_version_id) if solution_version_id else
            (self._active_spec(assignment).solution_version_id if self._active_spec(assignment) else None),
            created_by=user.id,
        )
        self.db.add(row)
        self.db.commit()
        self.db.refresh(row)
        return _spec_out(row)

    def attach_solution(self, user, assignment_id, document: dict, file_name: str) -> dict:
        assignment = self._assignment(user, assignment_id)
        notebook = self.db.scalar(
            select(Notebook).where(
                Notebook.kind == "solution",
                Notebook.source_ref == f"assignment:{assignment.id}:solution",
            ).limit(1)
        )
        if notebook is None:
            notebook = Notebook(
                user_id=user.id, title=f"Solution · {assignment.title}",
                kind="solution", source_ref=f"assignment:{assignment.id}:solution",
            )
            self.db.add(notebook)
            self.db.flush()
        version, _created = NotebookVersionService(self.db).create_version(
            notebook, document, kind="manual", actor_id=user.id, commit=False)
        # Persist the solution on the latest draft (or a fresh one).
        row = self._latest_draft(assignment.id)
        if row is None:
            row = AutogradeSpec(
                assignment_id=assignment.id,
                version=(self.db.scalar(select(func.max(AutogradeSpec.version))
                                        .where(AutogradeSpec.assignment_id == assignment.id)) or 0) + 1,
                status="draft", spec={"schema": 1, "criteria": {}}, created_by=user.id,
            )
            self.db.add(row)
            self.db.flush()
        row.solution_version_id = version.id
        self.db.commit()
        return {"version_id": str(version.id), "version_number": version.version_number,
                "file_name": file_name}

    # -- jobs ------------------------------------------------------------
    def request_verify(self, user, assignment_id, *, spec_version: int | None = None) -> dict:
        assignment = self._assignment(user, assignment_id)
        row = self._latest_draft(assignment.id)
        if row is None:
            raise Conflict("NO_SPEC", "Save a grading spec first")
        self._assert_no_pending(assignment.id, "autograde_verify")
        job = enqueue(self.db, "autograde_verify", {
            "assignment_id": str(assignment.id), "spec_id": str(row.id)}, priority=5)
        self.db.commit()
        return {"task_id": str(job.id), "status": "pending"}

    def request_generate(self, user, assignment_id) -> dict:
        assignment = self._assignment(user, assignment_id)
        row = self._latest_draft(assignment.id)
        if row is None or row.solution_version_id is None:
            raise Conflict("NO_SOLUTION", "Attach a solution notebook first")
        self._assert_no_pending(assignment.id, "autograde_generate")
        job = enqueue(self.db, "autograde_generate", {
            "assignment_id": str(assignment.id), "spec_id": str(row.id)}, priority=5)
        self.db.commit()
        return {"task_id": str(job.id), "status": "pending"}

    def _assert_no_pending(self, assignment_id, kind) -> None:
        from app.core.jobs import Job, JOB_PENDING, JOB_RUNNING

        rows = self.db.scalars(
            select(Job).where(
                Job.kind == kind, Job.status.in_((JOB_PENDING, JOB_RUNNING))
            )
        )
        for job in rows:
            if str((job.payload or {}).get("assignment_id")) == str(assignment_id):
                raise Conflict("TASK_IN_PROGRESS",
                               "A task is already running for this assignment")

    # -- verify ----------------------------------------------------------
    def execute_verify(self, assignment_id, spec_id, acknowledge_starter=False) -> dict:
        assignment = self.db.get(Assignment, uuid.UUID(str(assignment_id)))
        row = self.db.get(AutogradeSpec, uuid.UUID(str(spec_id)))
        if assignment is None or row is None:
            return {"ok": False, "steps": [{"step": "load", "status": "fail",
                                            "message": "assignment or spec missing"}]}
        rubric = self._rubric(assignment)
        rubric_keys = {c.key for c in rubric.criteria} if rubric else set()
        steps = []
        try:
            spec_mod.validate_spec(row.spec, rubric_keys=rubric_keys,
                                   dataset_slugs=self._datasets(),
                                   autograde_mode=assignment.autograde_mode)
            steps.append({"step": "validate", "status": "pass", "message": ""})
        except Conflict as exc:
            steps.append({"step": "validate", "status": "fail", "message": exc.message})
            return self._finish_verify(row, assignment, steps, None)

        solution = self._document(row.solution_version_id)
        if solution is None:
            steps.append({"step": "solution", "status": "fail",
                          "message": "The solution notebook is missing"})
            return self._finish_verify(row, assignment, steps, None)

        starter = self._document(assignment.starter_version_id)
        compiled = spec_mod.compile_for_runner(
            row.spec, version=row.version,
            starter_hashes=code_hashes(starter) if starter else [],
            dataset_files={}, placeholders={},
        )
        payload, ref_bytes, err = self._execute(solution, compiled, None, "reference")
        if payload is None or payload.get("status") != "ok" or ref_bytes is None:
            steps.append({"step": "reference", "status": "fail",
                          "message": (payload or {}).get("status") or err or "no result"})
            return self._finish_verify(row, assignment, steps, None)
        steps.append({"step": "reference", "status": "pass", "message": ""})

        payload2, ref_bytes2, _ = self._execute(solution, compiled, None, "reference")
        if _bundle_signature(ref_bytes) != _bundle_signature(ref_bytes2):
            steps.append({"step": "deterministic", "status": "fail",
                          "message": "The solution is not deterministic between runs"})
            return self._finish_verify(row, assignment, steps, None)
        steps.append({"step": "deterministic", "status": "pass", "message": ""})

        criteria = list(rubric.criteria) if rubric else []
        sol_payload, _, _ = self._execute(solution, compiled, ref_bytes, "grade")
        if sol_payload is None or sol_payload.get("status") != "ok":
            steps.append({"step": "solution_grade", "status": "fail",
                          "message": "The solution could not be graded"})
            return self._finish_verify(row, assignment, steps, None)
        sol_score = scoring.score_run(sol_payload.get("checks") or [], row.spec, criteria)
        if sol_score["auto_max"] <= 0 or sol_score["auto_score"] < sol_score["auto_max"]:
            steps.append({"step": "solution_grade", "status": "fail",
                          "message": f"Solution scored {sol_score['auto_score']}/{sol_score['auto_max']}"})
            return self._finish_verify(row, assignment, steps, None)
        steps.append({"step": "solution_grade", "status": "pass",
                      "message": f"{sol_score['auto_score']}/{sol_score['auto_max']}"})

        if starter is not None:
            st_payload, _, _ = self._execute(starter, compiled, ref_bytes, "grade")
            st_score = scoring.score_run(st_payload.get("checks") or [], row.spec, criteria) \
                if st_payload else {"auto_score": 0, "auto_max": sol_score["auto_max"]}
            fraction = (st_score["auto_score"] / st_score["auto_max"]) if st_score["auto_max"] else 0
            if fraction > settings.autograde_starter_max_fraction and not acknowledge_starter:
                steps.append({"step": "starter_grade", "status": "fail",
                              "message": f"The starter already scores {st_score['auto_score']}/{st_score['auto_max']}"})
                return self._finish_verify(row, assignment, steps, ref_bytes)
            steps.append({"step": "starter_grade", "status": "pass",
                          "message": f"{st_score['auto_score']}/{st_score['auto_max']}"})
        else:
            steps.append({"step": "starter_grade", "status": "warn",
                          "message": "No starter notebook"})

        return self._finish_verify(row, assignment, steps, ref_bytes)

    def _finish_verify(self, row, assignment, steps, ref_bytes):
        report = {"steps": steps, "ok": all(s["status"] != "fail" for s in steps)}
        row.verify_report = report
        if report["ok"] and ref_bytes is not None:
            sha = reference_mod.store_reference(self.db, self._last_reference_dir(ref_bytes))
            row.reference_sha256 = sha
            row.status = "verified"
            row.verified_at = utcnow()
            assignment.autograde_spec_id = row.id
        self.db.commit()
        return report

    def _last_reference_dir(self, ref_bytes):
        directory = Path(tempfile.mkdtemp(prefix="opencs-ref-"))
        import io
        import zipfile

        with zipfile.ZipFile(io.BytesIO(ref_bytes)) as archive:
            archive.extractall(directory)
        return directory

    # -- generate --------------------------------------------------------
    def execute_generate(self, assignment_id, spec_id) -> dict:
        assignment = self.db.get(Assignment, uuid.UUID(str(assignment_id)))
        row = self.db.get(AutogradeSpec, uuid.UUID(str(spec_id)))
        if assignment is None or row is None:
            return {"ok": False}
        solution = self._document(row.solution_version_id)
        starter = self._document(assignment.starter_version_id)
        if solution is None:
            return {"ok": False, "error": "The solution notebook is missing"}
        proposal = propose_from_documents(solution, starter)
        row.spec = proposal["spec"]
        row.rubric_proposal = proposal["rubric_proposal"]
        self.db.commit()
        return {"ok": True, **proposal}

    # -- submission hook -------------------------------------------------
    def on_submission(self, submission: Submission) -> AutogradeRun | None:
        if not settings.autograde_enabled:
            return None
        assignment = self.db.get(Assignment, submission.assignment_id)
        if assignment is None or assignment.autograde_mode == "off":
            return None
        spec_row = self._active_spec(assignment)
        if spec_row is None or spec_row.status != "verified":
            return None
        # Supersede queued runs of this student's older attempts.
        self.db.execute(
            update(AutogradeRun)
            .where(AutogradeRun.assignment_id == assignment.id,
                   AutogradeRun.user_id == submission.user_id,
                   AutogradeRun.status == "queued")
            .values(status="cancelled", cancel_reason="superseded")
        )
        run = AutogradeRun(
            assignment_id=assignment.id, submission_id=submission.id,
            user_id=submission.user_id, notebook_version_id=submission.notebook_version_id,
            status="queued", trigger="submit", queued_at=utcnow(),
            requested_by=submission.user_id,
        )
        self.db.add(run)
        self.db.flush()
        enqueue(self.db, "autograde_submission", {"run_id": str(run.id)}, priority=10)
        submission.autograde_status = "queued"
        return run

    # -- execution -------------------------------------------------------
    def execute_run(self, run_id) -> None:
        run = self.db.get(AutogradeRun, uuid.UUID(str(run_id)))
        if run is None or run.status not in ("queued", "running"):
            return
        claimed = self.db.execute(
            update(AutogradeRun)
            .where(AutogradeRun.id == run.id, AutogradeRun.status == "queued")
            .values(status="running", started_at=utcnow(), attempt=AutogradeRun.attempt + 1,
                    heartbeat_at=utcnow())
        ).rowcount
        self.db.commit()
        if not claimed:
            return
        self.db.refresh(run)
        assignment = self.db.get(Assignment, run.assignment_id)
        spec_row = self._active_spec(assignment) if assignment else None
        if spec_row is None or spec_row.status != "verified":
            self._cancel(run, "spec_missing")
            return
        rubric = self._rubric(assignment)
        if rubric is None:
            self._cancel(run, "spec_stale")
            return
        if spec_mod.spec_is_stale(spec_row.spec, {c.key for c in rubric.criteria}):
            self._cancel(run, "spec_stale")
            return
        document = self._document(run.notebook_version_id)
        if document is None:
            self._fail(run, "The submitted notebook could not be loaded")
            return
        ref_bytes = reference_mod.load_reference(self.db, spec_row.reference_sha256)
        if ref_bytes is None:
            self._fail(run, "The reference bundle is missing; re-verify the autograder")
            return
        starter = self._document(assignment.starter_version_id)
        compiled = spec_mod.compile_for_runner(
            spec_row.spec, version=spec_row.version,
            starter_hashes=code_hashes(starter) if starter else [],
            dataset_files={}, placeholders={},
        )
        payload, _ref, err = self._execute(document, compiled, ref_bytes, "grade")
        if payload is None:
            self._fail(run, err or "The grader produced no result")
            return
        checks = payload.get("checks") or []
        key_by_check = {}
        for key, crit in (spec_row.spec.get("criteria") or {}).items():
            for check in crit.get("checks") or []:
                key_by_check[check.get("id")] = key
        for result in checks:
            result["criterion_key"] = key_by_check.get(result.get("id"))
        criteria = list(rubric.criteria)
        run.notebook_status = payload.get("status")
        if payload.get("status") != "ok":
            checks = [{"id": c.get("id"), "outcome": "not_run",
                       "message": f"notebook status: {payload.get('status')}",
                       "criterion_key": key_by_check.get(c.get("id"))}
                      for c in compiled.get("checks") or []]
            scored = {"criteria": {}, "auto_score": 0.0, "auto_max": 0.0, "check_points": {}}
        else:
            scored = scoring.score_run(checks, spec_row.spec, criteria)
        run.status = "done"
        run.score = scored["auto_score"]
        run.max_score = scored["auto_max"]
        run.criteria = scored["criteria"]
        run.results = {"checks": checks, "sections": payload.get("sections"),
                       "process": payload.get("process"), "duration_s": payload.get("duration_s")}
        run.cells = payload.get("cells")
        run.notes = payload.get("notes")
        run.duration_s = payload.get("duration_s")
        run.runner_version = payload.get("runner_version")
        run.sandbox = sandbox_mod.get_sandbox().name
        run.spec_id = spec_row.id
        run.finished_at = utcnow()
        run._rubric_criteria = criteria  # consumed by policy
        if run.submission_id:
            apply_grade_policy(self.db, run, assignment, criteria, self._system_user())
        self.db.commit()

    def _cancel(self, run, reason):
        run.status = "cancelled"
        run.cancel_reason = reason
        run.finished_at = utcnow()
        self.db.commit()

    def _fail(self, run, message):
        run.status = "error"
        run.error = message[:4000]
        run.finished_at = utcnow()
        self.db.commit()

    # -- staging/execution helpers --------------------------------------
    def _execute(self, document: dict, compiled: dict, reference_zip: bytes | None,
                 mode: str):
        root = settings.grader_staging_dir or tempfile.gettempdir()
        staging = Path(tempfile.mkdtemp(prefix="opencs-autograde-", dir=root))
        try:
            (staging / "home").mkdir(parents=True, exist_ok=True)
            staging_mod.build_staging(staging, document, compiled, reference_zip)
            sandbox = sandbox_mod.get_sandbox()
            stdout, stderr, rc = sandbox.run(str(staging), mode, compiled)
            payload = sandbox_mod.parse_result(stdout)
            ref_bytes = None
            ref_dir = staging / "reference_out"
            if mode == "reference" and ref_dir.is_dir():
                ref_bytes = reference_mod.pack_directory(ref_dir)
            if payload is None:
                return None, ref_bytes, (stderr or "")[-2000:] or f"rc={rc}"
            return payload, ref_bytes, None
        finally:
            shutil.rmtree(staging, ignore_errors=True)

    def _document(self, version_id):
        if not version_id:
            return None
        try:
            _version, document = NotebookVersionService(self.db).load_version_by_id(version_id)
            return document
        except Exception:  # noqa: BLE001
            return None

    # -- API helpers -----------------------------------------------------
    def rerun(self, user, assignment_id, scope="latest") -> dict:
        assignment = self._assignment(user, assignment_id)
        spec_row = self._active_spec(assignment)
        if spec_row is None or spec_row.status != "verified":
            raise Conflict("AUTOGRADER_NOT_VERIFIED", "Verify the autograder first")
        latest = (
            select(Submission.id, Submission.user_id, Submission.notebook_version_id,
                   func.max(Submission.attempt_number))
            .where(Submission.assignment_id == assignment.id)
            .group_by(Submission.user_id)
        )
        queued = 0
        for submission_id, user_id, version_id, _attempt in self.db.execute(latest):
            existing = self.db.scalar(
                select(AutogradeRun.id).where(
                    AutogradeRun.submission_id == submission_id,
                    AutogradeRun.status.in_(("queued", "running"))).limit(1))
            if existing:
                continue
            run = AutogradeRun(
                assignment_id=assignment.id, submission_id=submission_id, user_id=user_id,
                notebook_version_id=version_id, status="queued", trigger="rerun",
                queued_at=utcnow(), requested_by=user.id)
            self.db.add(run)
            self.db.flush()
            enqueue(self.db, "autograde_submission", {"run_id": str(run.id)}, priority=50)
            queued += 1
        self.db.commit()
        return {"queued": queued, "skipped_in_progress": 0}

    def latest_run(self, submission_id) -> AutogradeRun | None:
        return self.db.scalar(
            select(AutogradeRun)
            .where(AutogradeRun.submission_id == submission_id)
            .order_by(AutogradeRun.created_at.desc()).limit(1))

    def run_out(self, run: AutogradeRun) -> dict:
        return _run_out(run, self.db)

    def reset_for_rubric_change(self, assignment: Assignment) -> None:
        """Delete unreleased auto drafts and mark the active spec stale."""
        from app.grading.models import GradeCriterionScore

        auto = list(self.db.scalars(
            select(SubmissionGrade).join(Submission, Submission.id == SubmissionGrade.submission_id)
            .where(Submission.assignment_id == assignment.id,
                   SubmissionGrade.source == "auto",
                   SubmissionGrade.released_at.is_(None))))
        for grade in auto:
            self.db.delete(grade)
        if auto:
            self.db.flush()


def _sanitize_id(value: str) -> str:
    clean = re.sub(r"[^a-z0-9_-]", "-", value.lower()).strip("-")
    return clean[:60] or "check"


def _top_level_names(document: dict | None) -> set[str]:
    names: set[str] = set()
    if not document:
        return names
    for cell in document.get("cells") or []:
        if cell.get("cell_type") != "code":
            continue
        try:
            tree = ast.parse(_source(cell))
        except SyntaxError:
            continue
        for node in tree.body:
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        names.add(target.id)
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                names.add(node.target.id)
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                names.add(node.name)
    return names


def propose_from_documents(solution: dict, starter: dict | None) -> dict:
    starter_names = _top_level_names(starter)
    section = "_preamble"
    buckets: dict[str, list[dict]] = {}
    for cell in solution.get("cells") or []:
        text = _source(cell)
        match = SECTION_RE.search(text)
        if match:
            section = "q" + match.group(1).lower()
        if cell.get("cell_type") == "code":
            buckets.setdefault(section, []).append(cell)

    criteria: dict[str, dict] = {}
    order: list[str] = []
    warnings: list[str] = []
    for sid, cells in buckets.items():
        assigned: list[str] = []
        defs: list[str] = []
        has_last = False
        for cell in cells:
            try:
                tree = ast.parse(_source(cell))
            except SyntaxError:
                continue
            for node in tree.body:
                if isinstance(node, ast.Assign):
                    for target in node.targets:
                        if isinstance(target, ast.Name):
                            assigned.append(target.id)
                elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                    assigned.append(node.target.id)
                elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    defs.append(node.name)
            if tree.body and isinstance(tree.body[-1], ast.Expr):
                has_last = True
        checks = []
        for name in dict.fromkeys(assigned):
            if name.startswith("_") or name in starter_names:
                continue
            checks.append({
                "id": _sanitize_id(f"{sid}-{name}"), "kind": "value", "name": name,
                "at": sid, "points": 1, "visibility": "hidden", "compare": {},
                "description": f"`{name}` matches the solution",
            })
        for name in dict.fromkeys(defs):
            if name.startswith("_") or name in starter_names:
                continue
            checks.append({
                "id": _sanitize_id(f"{sid}-{name}"), "kind": "function", "name": name,
                "at": sid, "points": 1, "visibility": "hidden", "cases": [],
                "hidden": {"count": 0}, "compare": {},
                "description": f"`{name}()` returns the right result",
            })
            warnings.append(f"{sid}: add example inputs for `{name}`")
        if has_last:
            checks.append({
                "id": _sanitize_id(f"{sid}-result"), "kind": "section_value", "at": sid,
                "points": 1, "visibility": "hidden", "compare": {},
                "description": f"The result shown at the end of {sid} matches the solution",
            })
        if not checks:
            continue
        criteria[sid] = {"section": sid, "manual": False, "checks": checks}
        order.append(sid)

    if not criteria:
        criteria["overall"] = {
            "section": "_all", "manual": False,
            "checks": [{"id": "overall-runs", "kind": "runs", "at": "_all", "points": 1,
                        "visibility": "hidden", "scope": "all", "max_errors": 0,
                        "description": "The notebook runs without errors"}],
        }
        order = ["overall"]
        warnings.append("No new names were detected; only a run check was proposed")

    spec = {
        "schema": 1,
        "runtime": {"cell_timeout_s": 20, "total_timeout_s": 120, "memory_mb": 384,
                    "seed": 0, "inputs": []},
        "datasets": [],
        "sections": {"mode": "auto", "custom": []},
        "criteria": criteria,
        "visibility": {"show_messages": "after_release", "show_expected_for_sample": True},
    }
    rubric_proposal = {
        "criteria": [
            {"key": sid, "label": sid.upper(), "max_points": sum(c["points"] for c in criteria[sid]["checks"])}
            for sid in order
        ],
        "unmatched": [],
        "warnings": warnings,
    }
    return {"spec": spec, "rubric_proposal": rubric_proposal}


def _spec_out(row: AutogradeSpec | None) -> dict | None:
    if row is None:
        return None
    return {
        "id": str(row.id), "version": row.version, "status": row.status,
        "spec": row.spec, "verify_report": row.verify_report,
        "rubric_proposal": row.rubric_proposal,
        "reference_sha256": row.reference_sha256,
        "solution_version_id": str(row.solution_version_id) if row.solution_version_id else None,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "verified_at": row.verified_at.isoformat() if row.verified_at else None,
    }


def _run_out(run: AutogradeRun, db) -> dict:
    rubric = None
    submission = db.get(Submission, run.submission_id) if run.submission_id else None
    criteria_out = []
    if submission is not None:
        rubric = db.scalar(select(Rubric).where(Rubric.assignment_id == submission.assignment_id))
    by_criterion = {}
    if rubric is not None:
        for crit in rubric.criteria:
            by_criterion[str(crit.id)] = crit
        for crit in rubric.criteria:
            criteria_out.append({
                "criterion_id": str(crit.id), "key": crit.key, "label": crit.label,
                "points": (run.criteria or {}).get(str(crit.id)),
                "max_points": crit.max_points, "manual": (run.criteria or {}).get(str(crit.id)) is None,
            })
    checks = (run.results or {}).get("checks") or []
    return {
        "id": str(run.id), "status": run.status, "trigger": run.trigger,
        "queued_at": _iso(run.queued_at), "started_at": _iso(run.started_at),
        "finished_at": _iso(run.finished_at), "duration_s": run.duration_s,
        "notebook_status": run.notebook_status, "score": run.score, "max_score": run.max_score,
        "criteria": criteria_out, "checks": checks, "cells": run.cells or [],
        "notes": run.notes or [], "spec_version": None, "spec_stale": False,
        "superseded": run.cancel_reason == "superseded", "error": run.error,
        "sandbox": run.sandbox, "runner_version": run.runner_version,
    }


def _iso(value):
    return value.isoformat() if value else None


def _bundle_signature(data: bytes | None) -> str:
    if not data:
        return ""
    import io
    import zipfile

    digest = hashlib.sha256()
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        for name in sorted(archive.namelist()):
            digest.update(name.encode())
            digest.update(archive.read(name))
    return digest.hexdigest()
