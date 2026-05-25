from .session_autosave import SessionAutosaveExtension
from krita import Krita

Krita.instance().addExtension(SessionAutosaveExtension(Krita.instance()))
