"""Windowed entry point for the installed application."""
import sys

sys.dont_write_bytecode = True

from dkse.desktop import main

raise SystemExit(main())
