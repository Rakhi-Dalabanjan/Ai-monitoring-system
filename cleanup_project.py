#!/usr/bin/env python3
"""
Project Cleanup Script for Land Monitoring Flask Application
This script removes test files, temporary files, and sets up prevention mechanisms.
"""

import os
import glob
import shutil
import sys
from pathlib import Path

class ProjectCleaner:
    def __init__(self, project_root):
        self.project_root = Path(project_root)
        self.deleted_files = []
        self.deleted_dirs = []
        
    def clean_test_files(self):
        """Remove all test files"""
        print("🧹 Cleaning test files...")
        
        # Test file patterns to remove
        test_patterns = [
            "test_*.py",
            "*_test.py", 
            "vlc_relay_test.py",
            "test*.py"
        ]
        
        for pattern in test_patterns:
            test_files = list(self.project_root.glob(pattern))
            for file_path in test_files:
                try:
                    if file_path.is_file():
                        print(f"  ❌ Removing: {file_path.name}")
                        file_path.unlink()
                        self.deleted_files.append(str(file_path))
                except Exception as e:
                    print(f"  ⚠️ Error removing {file_path}: {e}")
    
    def clean_utility_files(self):
        """Remove temporary utility files"""
        print("🧹 Cleaning utility files...")
        
        utility_files = [
            "check_timestamp.py",
            "create_test_alerts.py", 
            "esp32_polling_stream.py",
            "final_verification.py",
            "fix_camera5.py",
            "update_camera.py",
            "reset_admin_password.py",
            "prevent_test_files.py"
        ]
        
        for filename in utility_files:
            file_path = self.project_root / filename
            if file_path.exists():
                try:
                    print(f"  ❌ Removing: {filename}")
                    file_path.unlink()
                    self.deleted_files.append(str(file_path))
                except Exception as e:
                    print(f"  ⚠️ Error removing {filename}: {e}")
    
    def clean_documentation_files(self):
        """Remove documentation and markdown files"""
        print("🧹 Cleaning documentation files...")
        
        # Remove all MD files except essential ones
        essential_docs = ["README.md"]  # Keep only essential README if it exists
        
        md_files = list(self.project_root.glob("*.md"))
        for md_file in md_files:
            if md_file.name not in essential_docs:
                try:
                    print(f"  ❌ Removing: {md_file.name}")
                    md_file.unlink()
                    self.deleted_files.append(str(md_file))
                except Exception as e:
                    print(f"  ⚠️ Error removing {md_file.name}: {e}")
    
    def clean_batch_files(self):
        """Remove unnecessary batch and script files"""
        print("🧹 Cleaning script files...")
        
        script_files = [
            "cleanup_project.bat",
            "start_app.bat"
        ]
        
        for filename in script_files:
            file_path = self.project_root / filename
            if file_path.exists():
                try:
                    print(f"  ❌ Removing: {filename}")
                    file_path.unlink()
                    self.deleted_files.append(str(file_path))
                except Exception as e:
                    print(f"  ⚠️ Error removing {filename}: {e}")
    
    def clean_cache_files(self):
        """Remove Python cache files and directories"""
        print("🧹 Cleaning cache files...")
        
        # Remove __pycache__ directories
        pycache_dirs = list(self.project_root.rglob("__pycache__"))
        for cache_dir in pycache_dirs:
            try:
                print(f"  ❌ Removing cache dir: {cache_dir.relative_to(self.project_root)}")
                shutil.rmtree(cache_dir)
                self.deleted_dirs.append(str(cache_dir))
            except Exception as e:
                print(f"  ⚠️ Error removing {cache_dir}: {e}")
        
        # Remove .pyc files
        pyc_files = list(self.project_root.rglob("*.pyc"))
        for pyc_file in pyc_files:
            try:
                print(f"  ❌ Removing: {pyc_file.relative_to(self.project_root)}")
                pyc_file.unlink()
                self.deleted_files.append(str(pyc_file))
            except Exception as e:
                print(f"  ⚠️ Error removing {pyc_file}: {e}")
    
    def clean_log_files(self):
        """Remove log files"""
        print("🧹 Cleaning log files...")
        
        log_files = list(self.project_root.glob("*.log")) + list(self.project_root.glob("*.txt"))
        for log_file in log_files:
            # Keep important files
            if log_file.name in ["requirements.txt", "README.txt"]:
                continue
                
            try:
                print(f"  ❌ Removing: {log_file.name}")
                log_file.unlink()
                self.deleted_files.append(str(log_file))
            except Exception as e:
                print(f"  ⚠️ Error removing {log_file}: {e}")
    
    def create_gitignore(self):
        """Create a minimal .gitignore file"""
        print("📝 Creating minimal .gitignore...")
        
        gitignore_content = """# Python cache
__pycache__/
*.py[cod]
*$py.class

# Flask
instance/
.webassets-cache

# Environment variables
.env

# Database
*.db
*.sqlite3

# IDE
.vscode/
.idea/

# OS
.DS_Store
Thumbs.db

# Logs
*.log
"""
        
        gitignore_path = self.project_root / ".gitignore"
        try:
            with open(gitignore_path, 'w') as f:
                f.write(gitignore_content)
            print(f"  ✅ Created minimal .gitignore")
        except Exception as e:
            print(f"  ⚠️ Error creating .gitignore: {e}")
    
    def remove_cleanup_files(self):
        """Remove cleanup-related files"""
        print("🧹 Removing cleanup files...")
        
        cleanup_files = [
            "PROJECT_MAINTENANCE.md",
            "start_flask.ps1"
        ]
        
        for filename in cleanup_files:
            file_path = self.project_root / filename
            if file_path.exists():
                try:
                    print(f"  ❌ Removing: {filename}")
                    file_path.unlink()
                    self.deleted_files.append(str(file_path))
                except Exception as e:
                    print(f"  ⚠️ Error removing {filename}: {e}")
    
    def create_prevention_script(self):
        """Create a script to prevent test file creation"""
        print("🛡️ Creating prevention mechanism...")
        
        prevention_content = '''#!/usr/bin/env python3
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
        print("⚠️ WARNING: Test files detected!")
        print("The following test files were found:")
        for test_file in found_tests:
            print(f"  - {test_file.name}")
        print("\\nTo clean them up, run: python cleanup_project.py")
        return True
    
    return False

if __name__ == "__main__":
    if check_for_test_files():
        response = input("\\nDo you want to clean up these files now? (y/N): ")
        if response.lower() in ['y', 'yes']:
            os.system("python cleanup_project.py")
'''
        
        prevention_path = self.project_root / "prevent_test_files.py"
        try:
            with open(prevention_path, 'w') as f:
                f.write(prevention_content)
            print(f"  ✅ Created prevention script")
        except Exception as e:
            print(f"  ⚠️ Error creating prevention script: {e}")
    
    def create_startup_script(self):
        """Update startup script to check for test files"""
        print("🚀 Updating startup scripts...")
        
        # Update the batch file
        batch_content = '''@echo off
echo Starting Land Monitoring Flask Application...
echo.

REM Check for test files first
python prevent_test_files.py

REM Start the Flask application
echo Starting Flask application...
python run.py

pause
'''
        
        batch_path = self.project_root / "start_app.bat"
        try:
            with open(batch_path, 'w') as f:
                f.write(batch_content)
            print(f"  ✅ Updated start_app.bat")
        except Exception as e:
            print(f"  ⚠️ Error updating start_app.bat: {e}")
        
        # Update PowerShell script
        ps_content = '''# Land Monitoring Flask Application Startup Script
Write-Host "Starting Land Monitoring Flask Application..." -ForegroundColor Green
Write-Host ""

# Check for test files first
Write-Host "Checking for test files..." -ForegroundColor Yellow
python prevent_test_files.py

# Start the Flask application
Write-Host "Starting Flask application..." -ForegroundColor Green
python run.py
'''
        
        ps_path = self.project_root / "start_flask.ps1"
        try:
            with open(ps_path, 'w') as f:
                f.write(ps_content)
            print(f"  ✅ Updated start_flask.ps1")
        except Exception as e:
            print(f"  ⚠️ Error updating start_flask.ps1: {e}")
    
    def run_cleanup(self):
        """Run the complete cleanup process"""
        print("🎯 Starting Project Cleanup")
        print("=" * 50)
        
        # Clean different types of files
        self.clean_test_files()
        self.clean_utility_files()
        self.clean_documentation_files()
        self.clean_batch_files()
        self.clean_cache_files()
        self.clean_log_files()
        self.remove_cleanup_files()
        
        # Create minimal gitignore
        self.create_gitignore()
        
        # Summary
        print("\n" + "=" * 50)
        print("🎉 Aggressive Cleanup Complete!")
        print(f"📊 Files removed: {len(self.deleted_files)}")
        print(f"📁 Directories removed: {len(self.deleted_dirs)}")
        
        if self.deleted_files:
            print("\n📋 Deleted files:")
            for file_path in self.deleted_files[:15]:  # Show first 15
                print(f"  - {Path(file_path).name}")
            if len(self.deleted_files) > 15:
                print(f"  ... and {len(self.deleted_files) - 15} more files")
        
        print("\n✅ Project cleaned and simplified!")
        print("🚀 Only essential application files remain.")
        
        # Schedule self-deletion
        print("\n🗑️ Scheduling cleanup script for removal...")
        self_delete_script = """
import os
import time
import sys

# Wait a moment for the main script to finish
time.sleep(2)

# Remove the cleanup script itself
try:
    os.remove(sys.argv[1])
    print("✅ Cleanup script removed successfully!")
except Exception as e:
    print(f"⚠️ Could not remove cleanup script: {e}")
"""
        
        self_delete_path = self.project_root / "temp_self_delete.py"
        try:
            with open(self_delete_path, 'w') as f:
                f.write(self_delete_script)
            
            import subprocess
            import sys
            cleanup_script_path = self.project_root / "cleanup_project.py"
            subprocess.Popen([sys.executable, str(self_delete_path), str(cleanup_script_path)])
            
        except Exception as e:
            print(f"⚠️ Could not schedule self-deletion: {e}")

def main():
    """Main function"""
    script_dir = Path(__file__).parent
    cleaner = ProjectCleaner(script_dir)
    
    try:
        cleaner.run_cleanup()
    except KeyboardInterrupt:
        print("\n\n❌ Cleanup interrupted by user")
        sys.exit(1)
    except Exception as e:
        print(f"\n\n❌ Error during cleanup: {e}")
        sys.exit(1)

if __name__ == "__main__":
    main()
