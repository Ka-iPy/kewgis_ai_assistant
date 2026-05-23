import sys
import os
import json

# Add project to path
sys.path.append("/run/media/kai/HDD 500GB/Projects/kewgis_ai_assistant")

# Mock iface
class MockIface:
    def mapCanvas(self):
        return None
    def mainWindow(self):
        return None

iface = MockIface()

from tools.state import script_tracker
from tools import execute_tool

def test_script_recording():
    print("Testing script recording...")
    script_tracker.clear()
    
    # Execute a script via qgis_run_script
    code = "print('Hello from script')"
    execute_tool("qgis_run_script", {"script": code, "description": "Test Script"}, iface)
    
    # Execute code via qgis_execute_python_code
    code2 = "print('Hello from code')"
    execute_tool("qgis_execute_python_code", {"code": code2}, iface)
    
    scripts = script_tracker.get_scripts()
    if len(scripts) == 2:
        print("✅ Scripts recorded correctly.")
        print(f"Script 1: {scripts[0]['description']} - {scripts[0]['code']}")
        print(f"Script 2: {scripts[1]['description']} - {scripts[1]['code']}")
    else:
        print(f"❌ Script recording failed. Count: {len(scripts)}")

if __name__ == "__main__":
    try:
        test_script_recording()
    except Exception as e:
        print(f"❌ Test failed with error: {e}")
