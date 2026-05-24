import processing
from qgis.core import QgsProject, QgsMessageLog, Qgis

def extract_major_streams(layer_name, threshold=5):
    """
    Extracts major streams from a layer based on the 'network' (Strahler order) field.
    """
    expression = f"\"network\" >= {threshold}"
    output_name = f"major_streams_{threshold}"
    
    print(f"Extracting major streams from '{layer_name}' with expression: {expression}")
    
    # Use the improved extract_by_expression logic (via processing directly here for the script)
    try:
        result = processing.run(
            "native:extractbyexpression",
            {
                "INPUT": layer_name,
                "EXPRESSION": expression,
                "OUTPUT": "memory:" + output_name,
            }
        )
        
        out_layer = result["OUTPUT"]
        if out_layer:
            out_layer.setName(output_name)
            QgsProject.instance().addMapLayer(out_layer)
            print(f"Successfully created layer '{output_name}' with {out_layer.featureCount()} features.")
        else:
            print("Failed to create output layer.")
            
    except Exception as e:
        print(f"Error during extraction: {str(e)}")
        QgsMessageLog.logMessage(f"Manual extraction failed: {str(e)}", "GAIA", Qgis.MessageLevel.Critical)

# Example usage:
# extract_major_streams("streams", 5)
