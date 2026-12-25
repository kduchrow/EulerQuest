"""Brand-neutral environment variables.

The project is called EulerQuest, so new deployments use ``EULERQUEST_*`` env vars.
Existing installations (and the Docker/Unraid/HA-add-on templates) still set the
legacy ``MATHQUEST_*`` names. Both spellings are accepted: every ``EULERQUEST_<X>``
is preferred, and a value set under only one spelling is mirrored to the other at
import time, so all readers — new and old — see the same setting.
"""
from __future__ import annotations

import os

NEW = "EULERQUEST_"
LEGACY = "MATHQUEST_"


def apply_aliases(environ=None):
    """Mirror EULERQUEST_* <-> MATHQUEST_* for every key that is set on only one side."""
    env = os.environ if environ is None else environ
    changed = []
    for key in list(env.keys()):
        if key.startswith(NEW):
            other = LEGACY + key[len(NEW):]
        elif key.startswith(LEGACY):
            other = NEW + key[len(LEGACY):]
        else:
            continue
        if other not in env:
            env[other] = env[key]
            changed.append(other)
    return changed


apply_aliases()
