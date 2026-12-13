"""Trusted local entry point for isolated market program releases."""

import json
from pathlib import Path
import sqlite3
import subprocess

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from market import program_releases as releases


class Command(BaseCommand):
    help = "Seal, validate, adopt or roll back a fixed program in an isolated local marketplace."
    requires_system_checks = []

    def add_arguments(self, parser):
        commands = parser.add_subparsers(dest="operation", required=True)
        seal = commands.add_parser("seal")
        seal.add_argument("--source", type=Path, default=Path(settings.ROOT))
        seal.add_argument("--release-root", type=Path, required=True)
        seal.add_argument("--version", required=True)
        seal.add_argument("--source-revision")

        initialize = commands.add_parser("init")
        initialize.add_argument("--release-root", type=Path, required=True)
        initialize.add_argument("--instance", type=Path, required=True)
        initialize.add_argument("--port", type=int, required=True)
        initialize.add_argument("--validation", action="store_true")

        for operation in ("validate", "adopt", "rollback", "run", "status", "confirm"):
            command = commands.add_parser(operation)
            command.add_argument("--instance", type=Path, required=True)
            if operation in ("validate", "adopt", "rollback", "run"):
                command.add_argument("--candidate", required=operation != "run")
            if operation in ("adopt", "rollback", "confirm"):
                command.add_argument("--operation-id")
            if operation in ("adopt", "rollback"):
                command.add_argument("--expected-current")
            if operation == "validate":
                command.add_argument("--download-id", type=int, required=True)
                command.add_argument("--download-sha256", required=True)

    def handle(self, *args, **options):
        operation = options["operation"]
        instance = options.get("instance")
        candidate = options.get("candidate")
        try:
            if operation == "seal":
                result = releases.seal(
                    options["source"], options["release_root"], options["version"], options["source_revision"]
                )
                result = {name: value for name, value in result.items() if name != "files"}
            elif operation == "init":
                result = releases.init_instance(
                    options["release_root"], instance, options["port"], options["validation"]
                )
            elif operation == "validate":
                result = releases.verify_candidate(
                    instance, candidate, options["download_id"], options["download_sha256"]
                )
            elif operation == "adopt":
                result = releases.adopt(instance, candidate, options["operation_id"], options["expected_current"])
            elif operation == "rollback":
                result = releases.rollback(instance, candidate, options["operation_id"], options["expected_current"])
            elif operation == "confirm":
                result = releases.confirm(instance, options["operation_id"])
            elif operation == "run":
                releases.run(instance, candidate)
                return
            else:
                result = releases.instance_status(instance)
        except (releases.ProgramReleaseError, OSError, sqlite3.Error, subprocess.SubprocessError) as error:
            raise CommandError(str(error)) from error
        self.stdout.write(json.dumps(result, ensure_ascii=False, sort_keys=True))
