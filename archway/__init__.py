"""Archway - one window for an Archipelago multiworld.

The package runs in two ways:

  * inside Archipelago, as an APWorld (a folder or archway.apworld in custom_worlds):
    it adds an "Archway" entry to the Archipelago Launcher;
  * on its own:  python -m archway

It uses the Python standard library only.
"""
__version__ = "0.12.0"


def run(*args: str) -> None:
    """Start Archway and block until its window is closed."""
    from .app import main
    main(list(args))


try:  # inside Archipelago: offer Archway in the launcher
    from worlds import LauncherComponents as _launcher
except Exception:  # on its own, or an Archipelago whose launcher API differs: nothing to register
    pass
else:
    def _launch_component(*args: str) -> None:
        _launcher.launch(run, name="Archway", args=args)

    _options = {"func": _launch_component, "component_type": _launcher.Type.TOOL,
                "description": "Start your games, follow the room, ask for hints."}
    try:  # the tile's picture, read from inside the package
        _launcher.icon_paths["archway"] = f"ap:{__name__}/data/ui/icon.png"
        _options["icon"] = "archway"
    except Exception:
        pass
    try:
        _launcher.components.append(_launcher.Component("Archway", **_options))
    except TypeError:  # older launchers know neither description nor icon
        _launcher.components.append(_launcher.Component("Archway", func=_launch_component,
                                                        component_type=_launcher.Type.TOOL))
