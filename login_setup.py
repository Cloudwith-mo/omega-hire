#!/usr/bin/env python3
"""Simple script to open persistent browser profiles for manual login."""

from playwright.sync_api import sync_playwright
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent
USERDATA_DIR = PROJECT_ROOT / "userdata"

def open_indeed_profile():
    """Open Indeed with persistent profile for manual login."""
    indeed_dir = USERDATA_DIR / "indeed"
    indeed_dir.mkdir(parents=True, exist_ok=True)
    
    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            user_data_dir=str(indeed_dir),
            headless=False,
            viewport={"width": 1400, "height": 900}
        )
        page = context.new_page()
        page.goto("https://www.indeed.com")
        
        print("Browser opened for Indeed login.")
        print("Please log into Indeed in the browser window.")
        print("Press Enter when done to close the browser...")
        input()
        
        context.close()

def open_linkedin_profile():
    """Open LinkedIn with persistent profile for manual login."""
    linkedin_dir = USERDATA_DIR / "linkedin"
    linkedin_dir.mkdir(parents=True, exist_ok=True)
    
    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            user_data_dir=str(linkedin_dir),
            headless=False,
            viewport={"width": 1400, "height": 900}
        )
        page = context.new_page()
        page.goto("https://www.linkedin.com")
        
        print("Browser opened for LinkedIn login.")
        print("Please log into LinkedIn in the browser window.")
        print("Press Enter when done to close the browser...")
        input()
        
        context.close()

if __name__ == "__main__":
    print("Setting up persistent browser profiles...")
    print("1. Opening Indeed for login...")
    open_indeed_profile()
    
    print("\n2. Opening LinkedIn for login...")
    open_linkedin_profile()
    
    print("\nSetup complete! Your login sessions are now saved.")