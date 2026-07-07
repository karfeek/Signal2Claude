"""Message connectors (sources and sinks).

A connector abstracts *where messages come from and go to*. Signal will be one
implementation; a no-op placeholder is provided until then.
"""

from signal2claude.connectors.base import Connector
from signal2claude.connectors.placeholder import PlaceholderConnector
from signal2claude.connectors.signal import SignalConnector

__all__ = ["Connector", "PlaceholderConnector", "SignalConnector"]
