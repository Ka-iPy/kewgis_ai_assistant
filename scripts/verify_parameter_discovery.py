import sys
from unittest.mock import MagicMock

# Mock QGIS modules
qgis_core = MagicMock()
sys.modules['qgis'] = MagicMock()
sys.modules['qgis.core'] = qgis_core
sys.modules['qgis.gui'] = MagicMock()
sys.modules['qgis.analysis'] = MagicMock()
sys.modules['qgis.PyQt'] = MagicMock()
sys.modules['qgis.PyQt.QtCore'] = MagicMock()
sys.modules['qgis.PyQt.QtGui'] = MagicMock()
sys.modules['processing'] = MagicMock()

# Mock QgsProcessingAlgorithm behavior
class MockAlg:
    def __init__(self):
        self._params = []
    def addParameter(self, param):
        self._params.append(param)
    def parameterDefinitions(self):
        return self._params
    def tr(self, s):
        return s

qgis_core.QgsProcessingAlgorithm = MockAlg

# Import the algorithm class
from scripts.watershed_stream import WatershedAnalysisAlgorithm

def verify_parameter_discovery():
    alg = WatershedAnalysisAlgorithm()
    
    print("Before initAlgorithm():")
    params_before = alg.parameterDefinitions()
    print(f"Count: {len(params_before)}")
    
    print("\nCalling initAlgorithm()...")
    alg.initAlgorithm()
    
    print("\nAfter initAlgorithm():")
    params_after = alg.parameterDefinitions()
    print(f"Count: {len(params_after)}")
    for p in params_after:
        print(f"  - {p.name()}: {p.description()}")

    if len(params_after) > 0:
        print("\nSUCCESS: Parameters discovered correctly.")
    else:
        print("\nFAILURE: No parameters found.")

if __name__ == "__main__":
    verify_parameter_discovery()
