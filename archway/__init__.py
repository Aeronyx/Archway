"""Archway - one window for an Archipelago multiworld.

The package runs in two ways:

  * inside Archipelago, as an APWorld (a folder or archway.apworld in custom_worlds):
    it adds an "Archway" entry to the Archipelago Launcher;
  * on its own:  python -m archway

It uses the Python standard library only.
"""
__version__ = "0.1.0"


def run(*args: str) -> None:
    """Start Archway and block until its window is closed."""
    from .app import main
    main(list(args))


try:  # inside Archipelago: offer Archway in the launcher
    from worlds.LauncherComponents import Component, Type, components, launch as _launch_in_archipelago
except Exception:  # on its own, or an Archipelago whose launcher API differs: nothing to register
    pass
else:
    def _launch_component(*args: str) -> None:
        _launch_in_archipelago(run, name="Archway", args=args)

    _description = "One window for your multiworld: room, games, trackers, hints."
    try:
        components.append(Component("Archway", func=_launch_component, component_type=Type.TOOL,
                                    description=_description))
    except TypeError:  # older launchers have no description
        components.append(Component("Archway", func=_launch_component, component_type=Type.TOOL))
