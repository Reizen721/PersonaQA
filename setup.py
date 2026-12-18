"""Copy only the verified W17 snapshot and its runtime resources into wheels."""

from pathlib import Path
from runpy import run_path
from shutil import copyfile

from setuptools import setup
from setuptools.command.build_py import build_py


class BuildWithSnapshot(build_py):
    def run(self):
        super().run()
        if self.editable_mode:
            return
        source = Path(__file__).resolve().parent
        verify = run_path(str(source / "tools/preflight.py"))["verify"]
        resources = ["tools/preflight.py", "tools/verify_runs.py", "contracts/w17.json"]
        resources.extend("baseline/" + name for name in sorted(verify()))
        target = Path(self.build_lib) / "personaqa" / "_snapshot"
        for name in resources:
            (target / name).parent.mkdir(parents=True, exist_ok=True)
            copyfile(source / name, target / name)


setup(cmdclass={"build_py": BuildWithSnapshot})
