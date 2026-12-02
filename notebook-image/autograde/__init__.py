"""OpenCS autograder runner v2.

Executed inside a sandbox by ``backend/app/autograde/sandbox.py``:

    python -I -c BOOTSTRAP <runner_dir> <mode> <staging>

The judge (this process) reads the private spec and reference, spawns the
student process, evaluates the requested checks, and writes exactly one result
line to the private result fd. It never imports student objects.
"""

RUNNER_VERSION = "2.0.0"
RESULT_MARKER = "###OPENCE_AUTOGRADE###"
STUDENT_BOOTSTRAP = (
    "import sys; sys.path.insert(0, sys.argv[1]); "
    "from autograde.student import main; raise SystemExit(main())"
)
JUDGE_BOOTSTRAP = (
    "import sys; sys.path.insert(0, sys.argv[1]); "
    "from autograde.__main__ import main; raise SystemExit(main(sys.argv[2:]))"
)
EVAL_BOOTSTRAP = (
    "import sys; sys.path.insert(0, sys.argv[1]); "
    "from autograde.evaluate import main; raise SystemExit(main())"
)
