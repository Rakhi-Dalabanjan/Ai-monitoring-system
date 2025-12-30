#!/usr/bin/env python3
"""
Aggressive Project Cleanup Script for Land Monitoring Flask Application
This script removes ALL unnecessary files including test files, documentation, and utility scripts.
"""

import os
import glob
import shutil
import sys
from pathlib import Path

class AggressiveCleaner:
    def __init__(self, project_root):
        self.project_root = Path(project_root)
        self.deleted_files = []
        self.deleted_dirs = []
        
    def clean_test_files(self):
        """Remove all test files"""
        print("🧹 Cleaning test files...")
        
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
        """Remove ALL utility files"""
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
        """Remove ALL documentation and markdown files"""
        print("🧹 Cleaning documentation files...")
        
        md_files = list(self.project_root.glob("*.md"))
        for md_file in md_files:
            try:
                print(f"  ❌ Removing: {md_file.name}")
                md_file.unlink()
                self.deleted_files.append(str(md_file))
            except Exception as e:
                print(f"  ⚠️ Error removing {md_file.name}: {e}")
    
    def clean_script_files(self):
        """Remove script files"""
        print("🧹 Cleaning script files...")
        
        script_files = [
            "cleanup_project.bat",
            "start_app.bat",
            "start_flask.ps1"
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
            # Keep important files like requirements.txt
            if log_file.name in ["requirements.txt"]:
                continue
                
            try:
                print(f"  ❌ Removing: {log_file.name}")
                log_file.unlink()
                self.deleted_files.append(str(log_file))
            except Exception as e:
                print(f"  ⚠️ Error removing {log_file}: {e}")
    
    def create_minimal_gitignore(self):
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

# Database (comment out if you want to track your database)
# *.db
# *.sqlite3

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
    
    def run_aggressive_cleanup(self):
        """Run the aggressive cleanup process"""
        print("🎯 Starting AGGRESSIVE Project Cleanup")
        print("This will remove ALL unnecessary files including documentation!")
        print("=" * 60)
        
        # Ask for confirmation
        response = input("Are you sure you want to proceed? (type 'YES' to confirm): ")
        if response != 'YES':
            print("❌ Cleanup cancelled.")
            return
        
        # Clean everything
        self.clean_test_files()
        self.clean_utility_files()
        self.clean_documentation_files()
        self.clean_script_files()
        self.clean_cache_files()
        self.clean_log_files()
        
        # Create minimal gitignore
        self.create_minimal_gitignore()
        
        # Summary
        print("\n" + "=" * 60)
        print("🎉 AGGRESSIVE CLEANUP COMPLETE!")
        print(f"📊 Files removed: {len(self.deleted_files)}")
        print(f"📁 Directories removed: {len(self.deleted_dirs)}")
        
        if self.deleted_files:
            print("\n📋 Deleted files:")
            for file_path in self.deleted_files[:20]:
                print(f"  - {Path(file_path).name}")
            if len(self.deleted_files) > 20:
                print(f"  ... and {len(self.deleted_files) - 20} more files")
        
        print("\n✅ Project cleaned and simplified!")
        print("🚀 Only essential application files remain:")
        print("  - Flask application files (app/)")
        print("  - Database and config files")
        print("  - ESP32 code")
        print("  - Templates and static files")
        
        # Self-destruct
        print("\n🗑️ Removing this cleanup script...")
        try:
            # Schedule self-deletion
            import atexit
            atexit.register(lambda: os.remove(__file__) if os.path.exists(__file__) else None)
            print("✅ Cleanup script will be removed after execution!")
        except:
            print("⚠️ Please manually delete this cleanup script.")

def main():
    """Main function"""
    script_dir = Path(__file__).parent
    cleaner = AggressiveCleaner(script_dir)
    
    try:
        cleaner.run_aggressive_cleanup()
    except KeyboardInterrupt:
        print("\n\n❌ Cleanup interrupted by user")
        sys.exit(1)
    except Exception as e:
        print(f"\n\n❌ Error during cleanup: {e}")
        sys.exit(1)

if __name__ == "__main__":
    main()
