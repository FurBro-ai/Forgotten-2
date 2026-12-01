"""NektoBridge web application (no Discord)."""

from .server import Config, create_app, run

__all__ = ['Config', 'create_app', 'run']
__version__ = '1.0.0'
