"""Host-process spawner for the no-Docker, no-systemd deployment.

JupyterHub's stock ``LocalProcessSpawner`` calls ``pwd.getpwnam(user.name)``
when building a server's environment and home directory. That assumes one OS
account per Hub user, which the 12-endpoint tmux targets do not have: accounts
like ``student1`` do not exist there, so every spawn fails with ``KeyError``.

``OpenCSLocalSpawner`` keeps LocalProcessSpawner's process model (a single-user
server process, started and stopped by the Hub) but resolves the home directory
from configuration instead of passwd. Every user therefore shares one OS account
and one home tree, which is exactly what the deployment documents: there is no
per-user OS isolation here, only per-user directory separation.
"""

from __future__ import annotations

import os
import pwd
from typing import Any

from jupyterhub.spawner import LocalProcessSpawner
from traitlets import Unicode


class OpenCSLocalSpawner(LocalProcessSpawner):
    """LocalProcessSpawner that never looks a Hub user up in passwd."""

    # Real traitlets: as plain class attributes, `c.Spawner.home_root = ...` in
    # jupyterhub_config.py was silently ignored, so homes were created under the
    # fallback path while notebook_dir pointed at the configured one.
    service_user = Unicode("", config=True, help="OS account that owns the spawned servers")
    home_root = Unicode("", config=True, help="Root directory holding one subdirectory per Hub user")

    def _service_pw(self) -> pwd.struct_passwd:
        name = self.service_user or pwd.getpwuid(os.getuid()).pw_name
        return pwd.getpwnam(name)

    def user_env(self, env: dict[str, str]) -> dict[str, str]:
        """Build the child environment without a passwd lookup for the user.

        HOME/USER/LOGNAME are *assigned*, not defaulted: JupyterHub starts from
        its own environment, which already has HOME set to the Hub's home, so a
        setdefault would leave every server/kernel pointing at shared state.
        """
        pw = self._service_pw()
        home = self._home()
        env["HOME"] = home
        env["USER"] = self.user.name
        env["LOGNAME"] = self.user.name
        env.setdefault("SHELL", pw.pw_shell or "/bin/sh")
        env.setdefault("PATH", "/usr/local/bin:/usr/bin:/bin")
        # Per-user Jupyter/IPython/matplotlib state. Without this every user
        # shares ~/.local/share/jupyter/runtime, so kernel connection files and
        # logs collide and a kernel can inherit a stale/deleted directory.
        paths = {
            "JUPYTER_RUNTIME_DIR": os.path.join(home, ".local", "share", "jupyter", "runtime"),
            "JUPYTER_DATA_DIR": os.path.join(home, ".local", "share", "jupyter"),
            "IPYTHONDIR": os.path.join(home, ".ipython"),
            "MPLCONFIGDIR": os.path.join(home, ".config", "matplotlib"),
            "XDG_CACHE_HOME": os.path.join(home, ".cache"),
        }
        for key, path in paths.items():
            env[key] = path
            os.makedirs(path, mode=0o700, exist_ok=True)
        return env

    def _home(self) -> str:
        if self.home_root:
            home = os.path.join(self.home_root, self.user.name)
        else:
            home = os.path.join(self._service_pw().pw_dir, "opencs-runtime", "notebooks", self.user.name)
        os.makedirs(home, mode=0o700, exist_ok=True)
        return home

    def get_state(self) -> dict[str, Any]:
        state = super().get_state()
        state.setdefault("home_root", self.home_root)
        return state

    def make_preexec_fn(self, name: str):
        """Chdir the child into its per-user home (no setuid).

        ``LocalProcessSpawner`` never passes ``cwd=`` to Popen: its default
        preexec does ``set_user_setuid(name)``, which also chdirs to the passwd
        home. We return None there because these targets have no per-user OS
        accounts — but that also dropped the chdir, so the server and every
        kernel inherited the Hub's cwd. Once the Hub's release directory was
        pruned by a deploy, that path was ``(deleted)`` and ``ipykernel_launcher``
        crashed in ``os.getcwd()``. Chdir explicitly here.
        """
        home = self._home()

        def _preexec() -> None:
            try:
                os.chdir(home)
            except OSError:
                os.chdir("/tmp")

        return _preexec

    def start(self) -> tuple[str, str]:
        self.home_dir = self._home()
        # Spawner.notebook_dir is what the single-user server uses as its root;
        # keep it identical to the per-user home so kernels never see a
        # templated or shared directory.
        self.notebook_dir = self.home_dir
        return super().start()
