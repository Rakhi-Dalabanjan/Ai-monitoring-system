#!/usr/bin/env python3
"""
Test File Prevention Script
This script helps prevent accidental creation of test files.
"""

import os
import sys
from pathlib import Path

def check_for_test_files():
    """Check for test files and warn user"""
    project_root = Path(__file__).parent
    
    test_patterns = ["test_*.py", "*_test.py", "vlc_relay_test.py"]
    found_tests = []
    
    for pattern in test_patterns:
        found_tests.extend(list(project_root.glob(pattern)))
    
    if found_tests:
        print("WARNING: Test files detected!")
        print("The following test files were found:")
        for test_file in found_tests:
            print(f"  - {test_file.name}")
        print("\nTo clean them up, run: python cleanup_project.py")
        return True
    
    return False

if __name__ == "__main__":
    if check_for_test_files():
        response = input("\nDo you want to clean up these files now? (y/N): ")
        if response.lower() in ['y', 'yes']:
            os.system("python cleanup_project.py")
