import sys
import os
import json

# Mock iface
class MockIface:
    def mapCanvas(self):
        return None
    def mainWindow(self):
        return None
    def activeLayer(self):
        return None

iface = MockIface()

# Add project to path
sys.path.append("/run/media/kai/HDD 500GB/Projects/kewgis_ai_assistant")

from tools import execute_tool

def test_arcgeek_headless():
    print("Testing ArcGeek headless (no params)...")
    result = execute_tool("qgis_run_arcgeek_tool", {"algorithm": "coordinate"}, iface)
    data = json.loads(result)
    if data.get("ok") and "parameters" in data:
        print("✅ ArcGeek headless (no params) returned parameter info.")
    else:
        print(f"❌ ArcGeek headless (no params) failed: {result}")

def test_dependency_install():
    print("Testing dependency installation (dry run/small package)...")
    # We won't actually install to avoid messing with the environment too much, 
    # but we can check if the tool is registered and the logic is sound.
    result = execute_tool("qgis_install_python_dependency", {"packages": ["six"]}, iface)
    data = json.loads(result)
    if data.get("ok"):
        print("✅ Dependency installation tool worked.")
    else:
        print(f"❌ Dependency installation tool failed: {result}")

def test_logging_tool():
    print("Testing logging tool...")
    # This might fail if the plugin isn't actually loaded in a real QGIS instance,
    # but we can check if it's registered.
    result = execute_tool("qgis_get_log_messages", {}, iface)
    data = json.loads(result)
    # It will likely return "GaiaAlphaPlugin instance not found" in this mock environment
    if "GaiaAlphaPlugin instance not found" in data.get("error", ""):
        print("✅ Logging tool is registered and attempted to find plugin instance.")
    else:
        print(f"❌ Logging tool unexpected result: {result}")

if __name__ == "__main__":
    test_arcgeek_headless()
    # test_dependency_install() # Skip actual install in verification script unless needed
    test_logging_tool()
