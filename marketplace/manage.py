#!/usr/bin/env python3
"""Independent DSH market management entry."""
import os
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent/'upstream'))
os.environ.setdefault('DJANGO_SETTINGS_MODULE','settings')
from django.core.management import execute_from_command_line
if __name__=='__main__':
    execute_from_command_line(sys.argv)
