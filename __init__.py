def classFactory(iface):
    from .plugin import GaiaAlphaPlugin

    return GaiaAlphaPlugin(iface)
