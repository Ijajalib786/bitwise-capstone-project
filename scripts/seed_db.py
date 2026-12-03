"""Start the sandbox database and rebuild its synthetic data.

    .venv\\Scripts\\python.exe scripts\\seed_db.py

DESTROYS everything in the sandbox schema "ops", then recreates it from db/*.sql. It can only
reach the local Docker Compose container. Needs Docker Desktop running and config/.env.
"""

import shutil
import subprocess
import sys

from _project import ENV_FILE, ROOT


def main() -> int:
    if not ENV_FILE.exists():
        print("Missing config/.env. Copy config/.env.example to config/.env first.")
        return 1
    if shutil.which("docker") is None:
        print("Docker was not found. Install Docker Desktop and start it.")
        return 1

    compose = [
        "docker",
        "compose",
        "--file",
        str(ROOT / "docker-compose.yml"),
        "--project-directory",
        str(ROOT),
        "--env-file",
        str(ENV_FILE),
    ]
    if subprocess.run([*compose, "up", "-d", "--wait", "db"]).returncode != 0:
        print("The database did not start. Is Docker Desktop running?")
        return 1
    if subprocess.run([*compose, "exec", "-T", "db", "sh", "/sql/reset.sh"]).returncode != 0:
        print("Seeding failed. The previous data was left unchanged.")
        return 1

    print("\nSandbox database rebuilt.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
