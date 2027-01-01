# setup.py
from setuptools import setup

from setuptools.command.build_py import build_py
import os
import shutil

class CustomBuildPy(build_py):
    def run(self):
        super().run()
        # The python package is built into self.build_lib
        pkg_dir = os.path.join(self.build_lib, 'better_anonymity')
        # Copy the bash script assets into the built package.
        # tests/ ships too: `b-a test` runs $ROOT_DIR/tests/unit_logic.sh
        # and was broken in pip installs when tests were omitted
        # (Homebrew installs already included them).
        for d in ['bin', 'lib', 'config', 'tests']:
            dest = os.path.join(pkg_dir, d)
            if os.path.exists(d):
                shutil.copytree(d, dest, dirs_exist_ok=True)
        # VERSION must ship inside the wheel (MANIFEST.in only covers sdist)
        if os.path.exists('VERSION'):
            shutil.copyfile('VERSION', os.path.join(pkg_dir, 'VERSION'))

if __name__ == "__main__":
    setup(cmdclass={'build_py': CustomBuildPy})
