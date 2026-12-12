from qgis.core import (QgsProcessingAlgorithm, QgsProcessingParameterFeatureSource, 
                       QgsProcessingParameterBoolean, QgsProcessingParameterVectorDestination, 
                       QgsProcessing, QgsProcessingException, QgsField, QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsProcessingProvider,
                       QgsProcessingParameterNumber, QgsProcessingParameterCrs, QgsWkbTypes)
from qgis.PyQt.QtCore import QVariant, QCoreApplication

class CoordinateCalculatorAlgorithm(QgsProcessingAlgorithm):
    INPUT = 'INPUT'
    MODIFY = 'MODIFY'
    OUTPUT = 'OUTPUT'
    CALCULATE_XY = 'CALCULATE_XY'
    FORMAT_DD = 'FORMAT_DD'
    FORMAT_DMS = 'FORMAT_DMS'
    FORMAT_DMS2 = 'FORMAT_DMS2'
    PRECISION = 'PRECISION'
    CRS = 'CRS'

    def __init__(self):
        super().__init__()

    def tr(self, string):
        return QCoreApplication.translate('Processing', string)

    def createInstance(self):
        return CoordinateCalculatorAlgorithm()

    def name(self):
        return 'coordinate_calculator'

    def displayName(self):
        return self.tr('Calculate Coordinates')

    def group(self):
        return self.tr('ArcGeek Calculator')

    def groupId(self):
        return 'arcgeek_calculator'

    def flags(self):
        return super().flags() | QgsProcessingAlgorithm.FlagNoThreading

    def shortHelpString(self):
        return self.tr("""
        This algorithm calculates and adds coordinate information to a point layer in various formats.

        Parameters:
        - Input layer: The point layer to process.
        - Modify the current layer: If checked, modifies the input layer. Otherwise, creates a new layer.
        - Calculate XY: Adds X and Y fields with coordinates in the specified CRS.
        - Decimal Degrees: Adds latitude and longitude fields in decimal degrees.
        - Degrees Minutes Seconds (DDD° MM' SSS.ss" <N|S|E|W>): Adds fields with coordinates in DMS format.
        - Degrees Minutes Seconds (<N|S|E|W> DDD° MM' SSS.ss"): Adds fields with coordinates in alternative DMS format.
        - Precision: Set the number of decimal places for results.
        - CRS for calculations: Specify a CRS for the calculations. If not specified, the layer's CRS will be used.

        Note: Ensure that your input layer has a defined coordinate reference system (CRS) for accurate results.
        """)

    def initAlgorithm(self, config=None):
        self.addParameter(
            QgsProcessingParameterFeatureSource(
                self.INPUT,
                self.tr('Input layer'),
                [QgsProcessing.TypeVectorPoint]
            )
        )
        
        self.addParameter(
            QgsProcessingParameterBoolean(
                self.MODIFY,
                self.tr('Modify the current layer'),
                defaultValue=False
            )
        )
        
        self.addParameter(
            QgsProcessingParameterBoolean(
                "OVERWRITE_FIELDS",
                self.tr("Replace values in existing output fields when updating in place"),
                defaultValue=False,
                optional=True,
            )
        )
        self.addParameter(
            QgsProcessingParameterVectorDestination(
                self.OUTPUT,
                self.tr('Output layer'),
                optional=True
            )
        )

        self.addParameter(
            QgsProcessingParameterBoolean(
                self.CALCULATE_XY,
                self.tr('Calculate XY'),
                defaultValue=True
            )
        )

        self.addParameter(
            QgsProcessingParameterBoolean(
                self.FORMAT_DD,
                self.tr('Decimal Degrees'),
                defaultValue=False
            )
        )

        self.addParameter(
            QgsProcessingParameterBoolean(
                self.FORMAT_DMS,
                self.tr('Degrees Minutes Seconds (DDD° MM\' SSS.ss" <N|S|E|W>)'),
                defaultValue=False
            )
        )

        self.addParameter(
            QgsProcessingParameterBoolean(
                self.FORMAT_DMS2,
                self.tr('Degrees Minutes Seconds (<N|S|E|W> DDD° MM\' SSS.ss")'),
                defaultValue=False
            )
        )

        self.addParameter(
            QgsProcessingParameterNumber(
                self.PRECISION,
                self.tr('Precision'),
                type=QgsProcessingParameterNumber.Integer,
                minValue=0,
                maxValue=15,
                defaultValue=2
            )
        )

        self.addParameter(
            QgsProcessingParameterCrs(
                self.CRS,
                self.tr('CRS for calculations'),
                optional=True
            )
        )

    def processAlgorithm(self, parameters, context, feedback):
        from .feature_calculator import calculate

        source = self.parameterAsSource(parameters, self.INPUT, context)
        if not source or not source.sourceCrs().isValid():
            raise QgsProcessingException("Input must have a valid CRS")
        modify = self.parameterAsBool(parameters, self.MODIFY, context)
        precision = self.parameterAsInt(parameters, self.PRECISION, context)
        crs = self.parameterAsCrs(parameters, self.CRS, context)
        if not crs.isValid():
            crs = source.sourceCrs()
        projected = QgsCoordinateTransform(source.sourceCrs(), crs, context.transformContext())
        geographic = QgsCoordinateTransform(
            source.sourceCrs(), QgsCoordinateReferenceSystem("EPSG:4326"), context.transformContext()
        )
        xy = self.parameterAsBool(parameters, self.CALCULATE_XY, context)
        dd = self.parameterAsBool(parameters, self.FORMAT_DD, context)
        dms = self.parameterAsBool(parameters, self.FORMAT_DMS, context)
        dms2 = self.parameterAsBool(parameters, self.FORMAT_DMS2, context)
        fields = []
        for enabled, names in ((xy, ["X", "Y"]), (dd, ["DD_Lat", "DD_Lon"])):
            if enabled:
                fields.extend(QgsField(name, QVariant.Double, len=24, prec=precision) for name in names)
        for enabled, names in ((dms, ["DMS_Lat", "DMS_Lon"]), (dms2, ["Lat_DMS", "Lon_DMS"])):
            if enabled:
                fields.extend(QgsField(name, QVariant.String, len=40) for name in names)

        def evaluate(geom):
            if geom.isMultipart() or geom.type() != QgsWkbTypes.PointGeometry:
                raise QgsProcessingException("Use single point features for coordinate calculation")
            point = geom.asPoint()
            values = []
            if xy:
                local = projected.transform(point)
                values.extend([round(local.x(), precision), round(local.y(), precision)])
            if dd or dms or dms2:
                geo = geographic.transform(point)
                if dd:
                    values.extend([round(geo.y(), precision), round(geo.x(), precision)])
                for enabled, formatter in ((dms, convert_to_dms), (dms2, convert_to_dms2)):
                    if enabled:
                        values.extend([formatter(geo.y(), "lat", precision),
                                       formatter(geo.x(), "lon", precision)])
            return values

        return calculate(self, parameters, context, feedback, source, fields, evaluate, update=modify)


def convert_to_dms(decimal_degree, coord_type, precision):
    # Converts decimal degrees to DMS format with dynamic precision
    is_positive = decimal_degree >= 0
    decimal_degree = abs(decimal_degree)
    degrees = int(decimal_degree)
    minutes = int((decimal_degree - degrees) * 60)
    seconds = round((decimal_degree - degrees - minutes / 60) * 3600, precision)
    if seconds >= 60:
        seconds = 0
        minutes += 1
    if minutes >= 60:
        degrees += 1
        minutes = 0
    if coord_type == 'lat':
        direction = 'N' if is_positive else 'S'
    else:
        direction = 'E' if is_positive else 'W'
    # Format seconds with dynamic precision
    seconds_formatted = f"{seconds:0{precision+3}.{precision}f}"
    return f"{degrees:2d}° {minutes:02d}' {seconds_formatted}\" {direction}"

def convert_to_dms2(decimal_degree, coord_type, precision):
    # Converts decimal degrees to alternative DMS format with dynamic precision
    is_positive = decimal_degree >= 0
    decimal_degree = abs(decimal_degree)
    degrees = int(decimal_degree)
    minutes = int((decimal_degree - degrees) * 60)
    seconds = round((decimal_degree - degrees - minutes / 60) * 3600, precision)
    if seconds >= 60:
        seconds = 0
        minutes += 1
    if minutes >= 60:
        degrees += 1
        minutes = 0
    if coord_type == 'lat':
        direction = 'N' if is_positive else 'S'
    else:
        direction = 'E' if is_positive else 'W'
    seconds_formatted = f"{seconds:0{precision+3}.{precision}f}"
    return f"{direction} {degrees:2d}° {minutes:02d}' {seconds_formatted}\""

class ArcGeekCalculatorProvider(QgsProcessingProvider):
    def loadAlgorithms(self):
        self.addAlgorithm(CoordinateCalculatorAlgorithm())

    def id(self):
        return "arcgeek_calculator"

    def name(self):
        return self.tr("ArcGeek Calculator")

    def longName(self):
        return self.name()
