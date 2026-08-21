"""Client gateway routers (owned by the client backend).

Split from the former monolith ``backend/client/app/main.py`` into modular
FastAPI routers so the client API mirrors admin's ``app.api.v1`` structure.

Package name note: this is deliberately NOT ``app.api.v1``. ``backend/client/app``
is a namespace package merged with admin's ``app`` package on ``sys.path``, and
admin's ``app.api.v1`` (a regular package) always wins that merge — so client
routers live under ``app.gateway``, a name admin's ``app`` never declares. They
import admin's shared code (``app.core``, ``app.services``, ``app.models``,
``app.api.deps``) normally.
"""