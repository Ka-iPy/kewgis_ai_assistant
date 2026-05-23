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

from tools import execute_tool

def test_stac_tool_registration():
    print("Testing STAC tool registration...")
    from tools.registry import registry
    if "geoai_fetch_satellite_imagery" in registry.tools_dict:
        print("✅ STAC tool is registered.")
    else:
        print("❌ STAC tool is NOT registered.")

def test_stac_tool_schema():
    print("Testing STAC tool schema...")
    from tools.registry import registry
    tool = registry.tools_dict["geoai_fetch_satellite_imagery"]
    params = tool["function"]["parameters"]["properties"]
    expected = ["location", "bbox", "start_date", "end_date", "dataset", "max_cloud_cover"]
    missing = [p for p in expected if p not in params]
    if not missing:
        print("✅ STAC tool schema is correct.")
    else:
        print(f"❌ STAC tool schema is missing: {missing}")

if __name__ == "__main__":
    try:
        test_stac_tool_registration()
        test_stac_tool_schema()
    except Exception as e:
        print(f"❌ Test failed with error: {e}")
