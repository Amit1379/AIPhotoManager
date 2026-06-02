"""
config_io.py — Read and write persistent UI configuration.
"""

import json
import os
from pathlib import Path


def get_config_dir():
    """Return the config directory path, creating it if necessary."""
    if os.name == 'nt':  # Windows
        config_dir = Path(os.environ['APPDATA']) / 'AiPhotoManager'
    else:  # macOS, Linux
        config_dir = Path.home() / '.config' / 'AiPhotoManager'

    config_dir.mkdir(parents=True, exist_ok=True)
    return config_dir


def get_config_path():
    """Return the path to prefs.json."""
    return get_config_dir() / 'prefs.json'


def load_config():
    """Load configuration from prefs.json; return dict with defaults."""
    config_path = get_config_path()

    defaults = {
        'last_import_folder': str(Path.home()),
        'last_export_folder': str(Path.home()),
        'semantic_threshold': 0.22,
        'page_size': 20,
        'window_geometry': {'x': 100, 'y': 100, 'width': 1400, 'height': 900},
        'sidebar_collapsed': False,
        'last_tab': 0,
        'theme': 'light',
    }

    if config_path.exists():
        try:
            with open(config_path, 'r') as f:
                loaded = json.load(f)
            # Merge with defaults (loaded values override defaults)
            defaults.update(loaded)
        except (json.JSONDecodeError, IOError) as e:
            import logging
            logging.warning(f"Could not load config: {e}. Using defaults.")

    return defaults


def save_config(config):
    """Save configuration to prefs.json."""
    config_path = get_config_path()
    try:
        with open(config_path, 'w') as f:
            json.dump(config, f, indent=2)
    except IOError as e:
        import logging
        logging.error(f"Could not save config: {e}")


def save_window_geometry(window):
    """Save the main window's geometry to config."""
    config = load_config()
    config['window_geometry'] = {
        'x': window.x(),
        'y': window.y(),
        'width': window.width(),
        'height': window.height(),
    }
    save_config(config)


def restore_window_geometry(window, config):
    """Restore the main window's geometry from config."""
    geom = config.get('window_geometry', {})
    x = geom.get('x', 100)
    y = geom.get('y', 100)
    w = geom.get('width', 1400)
    h = geom.get('height', 900)

    window.setGeometry(x, y, w, h)
