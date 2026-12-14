"""Select an explicitly rebuilt lwIP archive for the diagnostic environments."""
from pathlib import Path
import json
Import('env')
size=int(env.GetProjectOption('custom_tcp_send_buffer'))
folder=Path(env.subst('$PROJECT_DIR'))/'.tcp-lwip'/str(size)
manifest=json.loads((folder/'manifest.json').read_text())
if manifest['tcp_send_buffer_bytes']!=size or manifest['members']!=93:
    raise RuntimeError('matching rebuilt lwIP archive is required')
env.Prepend(LIBPATH=[str(folder)])
env.Append(CPPDEFINES=[('SAFEGUARD_TCP_BUFFER_BYTES',size)])
