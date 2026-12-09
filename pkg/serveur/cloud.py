"""Demarrage du Macro Terminal sur un serveur (sans PC). Code d'acces = variable MT_CODE."""
import os
import server

code = os.environ.get("MT_CODE", "").strip()
if not code:
    raise SystemExit("Definis la variable MT_CODE (ton code d'acces).")
server._mob.update(on=True, code=code)   # acces protege par code
server.LOCAL = ()                        # personne n'est "local" sur un serveur
_run = server.app.run
server.app.run = lambda **kw: _run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)), threaded=True)
server.serve()
