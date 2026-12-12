from qgis.PyQt.QtCore import QCoreApplication
from qgis.core import (QgsProcessingAlgorithm, QgsProcessingParameterFeatureSource,
                       QgsProcessingParameterField, QgsProcessingParameterRasterDestination,
                       QgsProcessingParameterNumber, QgsProcessingParameterEnum,
                       QgsProcessingParameterExtent, QgsProcessingParameterBoolean,
                       QgsProcessingException, QgsProcessing)
import os
import warnings
import math

# ===== LAZY LOADING SYSTEM =====
# Libraries will be imported only when the tool is executed
# This prevents QGIS from freezing during plugin initialization

HAS_NUMPY = None
HAS_PYKRIGE = None
HAS_SCIPY = None

def _check_kriging_dependencies():
    """Check if required dependencies are available. Called only when tool is used."""
    global HAS_NUMPY, HAS_PYKRIGE, HAS_SCIPY
    
    if HAS_NUMPY is None:
        try:
            import numpy
            HAS_NUMPY = True
        except ImportError:
            HAS_NUMPY = False
    
    if HAS_SCIPY is None:
        try:
            import scipy
            HAS_SCIPY = True
        except ImportError:
            HAS_SCIPY = False
    
    if HAS_PYKRIGE is None:
        try:
            from pykrige.ok import OrdinaryKriging
            HAS_PYKRIGE = True
        except ImportError:
            HAS_PYKRIGE = False
    
    return HAS_NUMPY, HAS_SCIPY, HAS_PYKRIGE

def _get_kriging_missing_message():
    """Returns a user-friendly message about missing dependencies."""
    has_numpy, has_scipy, has_pykrige = _check_kriging_dependencies()
    missing = []
    
    if not has_numpy:
        missing.append("numpy")
    if not has_scipy:
        missing.append("scipy")
    if not has_pykrige:
        missing.append("pykrige")
    
    if missing:
        return (
            f"This tool requires the following Python libraries that are not installed: {', '.join(missing)}.\n\n"
            f"To install them, open the OSGeo4W Shell or your Python environment and run:\n"
            f"pip install {' '.join(missing)}\n\n"
            f"After installation, restart QGIS."
        )
    return None
# ===== END LAZY LOADING SYSTEM =====

class KrigingAnalysisAlgorithm(QgsProcessingAlgorithm):
    # Define constants for parameter names
    INPUT_LAYER = 'INPUT_LAYER'
    INPUT_FIELD = 'INPUT_FIELD'
    OUTPUT_CELLSIZE = 'OUTPUT_CELLSIZE'
    OUTPUT_EXTENT = 'OUTPUT_EXTENT'
    VARIOGRAM_MODEL = 'VARIOGRAM_MODEL'
    KRIGING_TYPE = 'KRIGING_TYPE'
    DRIFT_TYPE = 'DRIFT_TYPE'
    INCLUDE_ERROR = 'INCLUDE_ERROR'
    OUTPUT_RASTER = 'OUTPUT_RASTER'
    OUTPUT_ERROR = 'OUTPUT_ERROR'
    MIN_VALUE = 'MIN_VALUE'
    MAX_VALUE = 'MAX_VALUE'

    def createInstance(self):
        return KrigingAnalysisAlgorithm()

    def name(self):
        return 'kriginganalysis'

    def displayName(self):
        return self.tr('Kriging Analysis')

    def group(self):
        return self.tr('ArcGeek Calculator')

    def groupId(self):
        return 'arcgeekcalculator'

    def shortHelpString(self):
        return self.tr("""Performs kriging spatial interpolation on point data.
        
        Kriging is a geostatistical technique that interpolates the value of a field at an unobserved location from observations at nearby locations, weighted according to spatial covariance values.
        
        Parameters:
        - Input point layer: Vector layer containing points with values to interpolate.
        - Value field: Field containing the numeric values to interpolate.
        - Output cell size: Size of the pixels in the output raster (in layer units).
        - Output extent: Extent of the output raster layer.
        - Variogram model: Mathematical function that describes spatial correlation in the data.
        - Kriging type: Ordinary or Universal kriging. Universal kriging includes drift components.
        - Drift type: Drift components to include in Universal kriging.
        - Include error estimation: Generate an additional raster showing kriging variance.
        - Min value (optional): Minimum value allowed in output (leave empty for no limit).
        - Max value (optional): Maximum value allowed in output (leave empty for no limit).
        
        Outputs:
        - Output interpolated raster: Result of kriging interpolation in GeoTIFF format.
        - Output kriging variance (optional): Estimation error/uncertainty in GeoTIFF format.
        
        Requirements:
        - This tool requires the numpy, pykrige and scipy Python packages.
        - If they are not installed, the tool will provide installation instructions.
        """)

    def tr(self, string):
        """Translation function for the algorithm."""
        return QCoreApplication.translate('Processing', string)

    def checkDependencies(self):
        """Check if all required dependencies are installed."""
        return _get_kriging_missing_message()

    def initAlgorithm(self, config=None):
        """Define the inputs and outputs of the algorithm."""
        # Input point layer
        self.addParameter(
            QgsProcessingParameterFeatureSource(
                self.INPUT_LAYER,
                self.tr('Input point layer'),
                [QgsProcessing.TypeVectorPoint]
            )
        )
        
        # Value field to interpolate
        self.addParameter(
            QgsProcessingParameterField(
                self.INPUT_FIELD,
                self.tr('Value field to interpolate'),
                parentLayerParameterName=self.INPUT_LAYER,
                type=QgsProcessingParameterField.Numeric
            )
        )
        
        # Cell size
        self.addParameter(
            QgsProcessingParameterNumber(
                self.OUTPUT_CELLSIZE,
                self.tr('Output cell size (use larger values for projected CRS in meters, e.g. 100-1000)'),
                QgsProcessingParameterNumber.Double,
                defaultValue=10.0,
                minValue=0.01
            )
        )
        
        # Output extent
        self.addParameter(
            QgsProcessingParameterExtent(
                self.OUTPUT_EXTENT,
                self.tr('Output extent (xmin,xmax,ymin,ymax)'),
                optional=True
            )
        )
        
        # Variogram model
        variogram_models = ['linear', 'power', 'gaussian', 'spherical', 'exponential', 'hole-effect']
        self.addParameter(
            QgsProcessingParameterEnum(
                self.VARIOGRAM_MODEL,
                self.tr('Variogram model'),
                options=variogram_models,
                defaultValue=3  # spherical
            )
        )
        
        # Kriging type
        kriging_types = ['Ordinary Kriging', 'Universal Kriging']
        self.addParameter(
            QgsProcessingParameterEnum(
                self.KRIGING_TYPE,
                self.tr('Kriging type'),
                options=kriging_types,
                defaultValue=0  # Ordinary Kriging
            )
        )
        
        # Drift type (only for Universal Kriging)
        drift_types = ['none', 'regional linear', 'regional quadratic', 'point logarithmic', 'external-z', 'specified']
        self.addParameter(
            QgsProcessingParameterEnum(
                self.DRIFT_TYPE,
                self.tr('Drift type (only for Universal Kriging)'),
                options=drift_types,
                defaultValue=1,  # regional linear
                optional=True
            )
        )
        
        # Include error estimation
        self.addParameter(
            QgsProcessingParameterBoolean(
                self.INCLUDE_ERROR,
                self.tr('Include error estimation'),
                defaultValue=False
            )
        )
        
        # Min value (optional)
        self.addParameter(
            QgsProcessingParameterNumber(
                self.MIN_VALUE,
                self.tr('Minimum value (optional)'),
                QgsProcessingParameterNumber.Double,
                optional=True
            )
        )
        
        # Max value (optional)
        self.addParameter(
            QgsProcessingParameterNumber(
                self.MAX_VALUE,
                self.tr('Maximum value (optional)'),
                QgsProcessingParameterNumber.Double,
                optional=True
            )
        )
        
        # Output raster
        self.addParameter(
            QgsProcessingParameterRasterDestination(
                self.OUTPUT_RASTER,
                self.tr('Output interpolated raster'),
                defaultValue='TEMPORARY_OUTPUT'
            )
        )
        
        # Output error raster (optional)
        self.addParameter(
            QgsProcessingParameterRasterDestination(
                self.OUTPUT_ERROR,
                self.tr('Output kriging variance'),
                optional=True,
                createByDefault=False,
                defaultValue='TEMPORARY_OUTPUT'  # Default to temporary output
            )
        )

    def checkParameterValues(self, parameters, context):
        """This function is called before the algorithm runs to validate parameters."""
        # Check for required libraries before processing (lazy check)
        error_message = self.checkDependencies()
        
        if error_message:
            return False, self.tr(error_message)
        
        # Validate min/max values if both are provided
        min_value_param = parameters.get(self.MIN_VALUE)
        max_value_param = parameters.get(self.MAX_VALUE)
        
        min_value_set = min_value_param is not None and min_value_param != ''
        max_value_set = max_value_param is not None and max_value_param != ''
        
        if min_value_set and max_value_set:
            min_value = self.parameterAsDouble(parameters, self.MIN_VALUE, context)
            max_value = self.parameterAsDouble(parameters, self.MAX_VALUE, context)
            
            if min_value >= max_value:
                return False, self.tr("Maximum value must be greater than minimum value.")
        
        # All checks passed
        return super().checkParameterValues(parameters, context)

    @staticmethod
    def write_grid(path, values, left, top, size, crs):
        """Write the sample grid at its actual pixel corners and check the saved dataset."""
        from osgeo import gdal
        import numpy as np

        if not crs.isValid():
            raise QgsProcessingException("Kriging requires a valid source CRS")
        rows, cols = values.shape
        grid = (left, size, 0, top, 0, -size)
        memory = gdal.GetDriverByName("MEM").Create("", cols, rows, 1, gdal.GDT_Float32)
        memory.SetGeoTransform(grid)
        memory.SetProjection(crs.toWkt())
        band = memory.GetRasterBand(1)
        band.SetNoDataValue(-9999)
        data = np.ma.masked_invalid(values).filled(-9999)
        if band.WriteArray(np.flipud(data)) != 0:
            raise QgsProcessingException("GDAL could not write kriging values")
        options = {}
        if path.lower().endswith((".tif", ".tiff")):
            options = {"format": "GTiff", "creationOptions": ["COMPRESS=LZW"]}
        try:
            out = gdal.Translate(path, memory, **options)
            if out is None:
                raise QgsProcessingException(f"Failed to create {path}")
            out.FlushCache()
            out = None
            saved = gdal.Open(path)
            if (saved is None or (saved.RasterYSize, saved.RasterXSize) != (rows, cols)
                    or not saved.GetSpatialRef()
                    or not memory.GetSpatialRef().IsSame(saved.GetSpatialRef())
                    or not np.allclose(saved.GetGeoTransform(), grid, rtol=1e-11, atol=1e-10)):
                raise QgsProcessingException(f"Invalid kriging raster or CRS at {path}")
        except RuntimeError as exc:
            raise QgsProcessingException(f"Could not write {path}: {exc}") from exc

    def processAlgorithm(self, parameters, context, feedback):
        """Run the algorithm."""
        # ===== LAZY LOADING: Import heavy libraries only when tool is executed =====
        error_message = self.checkDependencies()
        if error_message:
            raise QgsProcessingException(self.tr(error_message))
        
        # Now import the libraries since we know they're available
        import numpy as np
        from pykrige.ok import OrdinaryKriging
        from pykrige.uk import UniversalKriging
        # ===== END LAZY LOADING =====

        # Load parameters
        source = self.parameterAsSource(parameters, self.INPUT_LAYER, context)
        if source is None:
            raise QgsProcessingException("Select a point layer")
        field_name = self.parameterAsString(parameters, self.INPUT_FIELD, context)
        cell_size = self.parameterAsDouble(parameters, self.OUTPUT_CELLSIZE, context)
        extent = self.parameterAsExtent(parameters, self.OUTPUT_EXTENT, context, source.sourceCrs())
        variogram_model_idx = self.parameterAsEnum(parameters, self.VARIOGRAM_MODEL, context)
        kriging_type_idx = self.parameterAsEnum(parameters, self.KRIGING_TYPE, context)
        drift_type_idx = self.parameterAsEnum(parameters, self.DRIFT_TYPE, context)
        include_error = self.parameterAsBool(parameters, self.INCLUDE_ERROR, context)
        
        # Check min/max value parameters - directly use them if provided
        min_value_param = parameters.get(self.MIN_VALUE)
        max_value_param = parameters.get(self.MAX_VALUE)
        
        min_value = None
        max_value = None
        
        if min_value_param is not None and min_value_param != '':
            min_value = self.parameterAsDouble(parameters, self.MIN_VALUE, context)
            feedback.pushInfo(self.tr(f'Minimum value limit will be applied: {min_value}'))
        
        if max_value_param is not None and max_value_param != '':
            max_value = self.parameterAsDouble(parameters, self.MAX_VALUE, context)
            feedback.pushInfo(self.tr(f'Maximum value limit will be applied: {max_value}'))
        
        output_raster = self.parameterAsOutputLayer(parameters, self.OUTPUT_RASTER, context)
        
        # Handle the output error parameter
        output_error = None
        if include_error:
            output_error = self.parameterAsOutputLayer(parameters, self.OUTPUT_ERROR, context)
            feedback.pushInfo(self.tr(f'Error estimation will be saved to: {output_error}'))

        if include_error and not output_error:
            from qgis.core import QgsProcessingUtils
            output_error = QgsProcessingUtils.generateTempFilename("kriging_variance.tif")
        if output_error and os.path.abspath(output_error) == os.path.abspath(output_raster):
            raise QgsProcessingException("Choose separate output paths for interpolation and variance")

        # Configure processing based on parameters
        variogram_models = ['linear', 'power', 'gaussian', 'spherical', 'exponential', 'hole-effect']
        variogram_model = variogram_models[variogram_model_idx]
        
        is_universal = (kriging_type_idx == 1)
        
        drift_types = ['none', 'regional_linear', 'regional_quadratic', 'point_logarithmic', 'external_Z', 'specified']
        drift_type = drift_types[drift_type_idx] if is_universal else None

        # Get CRS from source
        crs = source.sourceCrs()
        feedback.pushInfo(self.tr(f'Using CRS: {crs.authid()}'))
        
        # Use input layer extent if not specified
        if extent.isNull() or not parameters.get(self.OUTPUT_EXTENT):
            extent = source.sourceExtent()
            feedback.pushInfo(self.tr('Using input layer extent'))
            
            # Expand extent slightly to ensure all points are included
            buffer_size = cell_size * 3
            extent.grow(buffer_size)
        
        # Validate extent and create output grid
        if extent.width() <= 0 or extent.height() <= 0:
            raise QgsProcessingException(self.tr('Invalid extent. Width and height must be greater than 0.'))
        
        # Create grid definition
        grid_width = int(math.ceil(extent.width() / cell_size))
        grid_height = int(math.ceil(extent.height() / cell_size))
        
        if grid_width <= 0 or grid_height <= 0:
            raise QgsProcessingException(self.tr('Invalid grid dimensions. Please check cell size and extent.'))

        # --- GRID SIZE SAFETY CHECK ---
        # PyKrige builds a distance matrix of shape (n_grid_cells, n_data_points).
        # Each element is a float64 (8 bytes), so memory grows very fast.
        # Limit to 2,000,000 cells to avoid out-of-memory crashes on typical hardware.
        MAX_GRID_CELLS = 2_000_000
        total_cells = grid_width * grid_height
        if total_cells > MAX_GRID_CELLS:
            # Suggest the minimum cell size that would keep the grid within the limit
            min_safe_cell_size = math.sqrt(
                (extent.width() * extent.height()) / MAX_GRID_CELLS
            )
            raise QgsProcessingException(
                self.tr(
                    f'The output grid is too large ({grid_width} x {grid_height} = {total_cells:,} cells). '
                    f'This would require several gigabytes of RAM and will crash QGIS.\n\n'
                    f'Please increase the cell size. '
                    f'For your current extent, the minimum recommended cell size is '
                    f'{min_safe_cell_size:.1f} (in the same units as your CRS).\n\n'
                    f'Tip: For projected CRS (meters), use values like 500, 1000 or larger '
                    f'depending on your study area size.'
                )
            )
        # --- END GRID SIZE SAFETY CHECK ---

        feedback.pushInfo(self.tr(f'Output grid: {grid_width} x {grid_height} cells, cell size: {cell_size}'))
        feedback.pushInfo(self.tr(f'Extent: ({extent.xMinimum()}, {extent.yMinimum()}) - ({extent.xMaximum()}, {extent.yMaximum()})'))
        
        # Extract data from source
        x_coords = []
        y_coords = []
        values = []
        
        total_features = source.featureCount()
        for current, feature in enumerate(source.getFeatures()):
            if feedback.isCanceled():
                raise QgsProcessingException("Kriging cancelled")
                
            if not feature.hasGeometry() or feature.geometry().isEmpty():
                continue
            if feature.geometry().isMultipart():
                raise QgsProcessingException("Convert multipart points to single parts first")
            point = feature.geometry().asPoint()
            val = feature[field_name]
            
            # Skip if value is None or not valid
            if val is None or not isinstance(val, (int, float)) or not math.isfinite(val):
                continue
                
            x_coords.append(point.x())
            y_coords.append(point.y())
            values.append(float(val))
            
            feedback.setProgress(int(current * 20 / max(total_features, 1)))  # First 20% for data loading
        
        # Check if we have enough points
        if len(values) < 3:
            raise QgsProcessingException(self.tr('Not enough valid points for kriging interpolation (minimum 3 required).'))
        
        feedback.pushInfo(self.tr(f'Using {len(values)} points for interpolation'))
        feedback.pushInfo(self.tr(f'Value range: {min(values)} to {max(values)}'))
        
        # Suppress warnings from PyKrige
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            
            feedback.pushInfo(self.tr(f'Starting kriging with {variogram_model} variogram model...'))
            
            # PyKrige expects increasing Y. The raster is anchored at the upper left.
            x_min, y_max = extent.xMinimum(), extent.yMaximum()
            grid_x = x_min + (np.arange(grid_width) + 0.5) * cell_size
            grid_y = y_max - (np.arange(grid_height)[::-1] + 0.5) * cell_size

            # Perform kriging based on type
            if is_universal:
                feedback.pushInfo(self.tr(f'Using Universal Kriging with drift type: {drift_type}'))
                
                # Convert drift_type to the format expected by UniversalKriging
                if drift_type == 'none':
                    uk_drift_terms = []
                elif drift_type == 'regional_linear':
                    uk_drift_terms = ['regional_linear']
                elif drift_type == 'regional_quadratic':
                    uk_drift_terms = ['regional_linear', 'regional_quadratic']
                else:
                    # Default to regional_linear if not recognized
                    uk_drift_terms = ['regional_linear']
                    
                # Create Universal Kriging model
                krig = UniversalKriging(
                    np.array(x_coords),
                    np.array(y_coords),
                    np.array(values),
                    variogram_model=variogram_model,
                    drift_terms=uk_drift_terms,
                    exact_values=True  # Force exact interpolation at data points
                )
            else:
                feedback.pushInfo(self.tr('Using Ordinary Kriging'))
                
                # Create Ordinary Kriging model
                krig = OrdinaryKriging(
                    np.array(x_coords),
                    np.array(y_coords),
                    np.array(values),
                    variogram_model=variogram_model,
                    exact_values=True  # Force exact interpolation at data points
                )
            
            # Perform kriging interpolation
            feedback.setProgress(30)  # 30% progress after setup
            feedback.pushInfo(self.tr('Executing kriging interpolation...'))
            z, ss = krig.execute('grid', grid_x, grid_y)
            feedback.setProgress(60)  # 60% progress after calculation
            
            # Apply min/max limits if provided
            apply_limits = min_value is not None or max_value is not None
            
            if apply_limits:
                if min_value is not None and max_value is not None:
                    # Apply both min and max limits
                    feedback.pushInfo(f"Applying limits: min={min_value}, max={max_value}")
                    # Count values to see what's happening
                    below_min = np.sum(z < min_value)
                    above_max = np.sum(z > max_value)
                    feedback.pushInfo(f"Values below min: {below_min}")
                    feedback.pushInfo(f"Values above max: {above_max}")
                    
                    # Now apply the limits
                    z = np.clip(z, min_value, max_value)
                    
                    # Verify the limits were applied
                    new_below_min = np.sum(z < min_value)
                    new_above_max = np.sum(z > max_value)
                    feedback.pushInfo(f"After clipping - Values below min: {new_below_min}")
                    feedback.pushInfo(f"After clipping - Values above max: {new_above_max}")
                    
                elif min_value is not None:
                    # Apply just min limit
                    feedback.pushInfo(f"Applying minimum limit: {min_value}")
                    # Count values to see what's happening
                    below_min = np.sum(z < min_value)
                    feedback.pushInfo(f"Values below min: {below_min}")
                    
                    # Now apply the limit
                    z = np.maximum(z, min_value)
                    
                    # Verify the limit was applied
                    new_below_min = np.sum(z < min_value)
                    feedback.pushInfo(f"After applying minimum - Values below min: {new_below_min}")
                    
                elif max_value is not None:
                    # Apply just max limit
                    feedback.pushInfo(f"Applying maximum limit: {max_value}")
                    # Count values to see what's happening
                    above_max = np.sum(z > max_value)
                    feedback.pushInfo(f"Values above max: {above_max}")
                    
                    # Now apply the limit
                    z = np.minimum(z, max_value)
                    
                    # Verify the limit was applied
                    new_above_max = np.sum(z > max_value)
                    feedback.pushInfo(f"After applying maximum - Values above max: {new_above_max}")
            
            if feedback.isCanceled():
                raise QgsProcessingException("Kriging cancelled")
            self.write_grid(output_raster, z, x_min, y_max, cell_size, crs)
            feedback.pushInfo(f"Saved interpolated values to {output_raster}")
            feedback.setProgress(90)
            if include_error:
                if feedback.isCanceled():
                    raise QgsProcessingException("Kriging cancelled")
                self.write_grid(output_error, ss, x_min, y_max, cell_size, crs)
                feedback.pushInfo(f"Saved variance to {output_error}")

        feedback.setProgress(100)
        
        # Return results
        results = {self.OUTPUT_RASTER: output_raster}
        if include_error and output_error:
            results[self.OUTPUT_ERROR] = output_error
            
        return results