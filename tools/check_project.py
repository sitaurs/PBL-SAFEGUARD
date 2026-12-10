#!/usr/bin/env python3
"""Check this checkout without hardware, deployment, or a cloud connection."""
import ast
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
COMPONENTS = ('engine', 'relay', 'sgsm', 'server', 'stb-monitor', 'tools',
              'bench', 'diagnostics', 'bridge', 'deploy')
TESTS = ('engine/temporal_selftest.py', 'engine/engine_selftest.py',
         'server/viewer_selftest.py',
         'relay/preview_selftest.py', 'relay/enhance_selftest.py',
         'sgsm/selftest.py')


def main():
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--contract', action='store_true', help='Also validate the API contract and STB bridge')
    args = parser.parse_args()
    if shutil.which('openssl') is None:
        raise SystemExit('openssl is required for the SGSM self-test.')
    for module in ('aiohttp', 'PIL'):
        try:
            __import__(module)
        except ImportError:
            raise SystemExit('Install requirements/stb.txt before running checks.') from None
    sources = []
    for name in COMPONENTS:
        for path in (ROOT / name).rglob('*.py'):
            if not any(part in {'.pio', '__pycache__', '.venv'} for part in path.parts):
                ast.parse(path.read_text(), filename=str(path))
                sources.append(path)
    print(f'PASS Python syntax: {len(sources)} source files', flush=True)
    for path in sorted(ROOT.rglob('*.sh')):
        if '.git' not in path.parts and '.pio' not in path.parts:
            subprocess.run(['bash', '-n', str(path)], check=True)
    print('PASS shell syntax', flush=True)
    manifest = json.loads((ROOT / 'models/checksums.json').read_text())
    for name, expected in manifest.items():
        path = ROOT / 'models' / name
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        if path.stat().st_size != expected['bytes'] or digest != expected['sha256']:
            raise SystemExit(f'Model checksum mismatch: {name}')
    print(f'PASS model checksums: {len(manifest)} files', flush=True)
    for test in TESTS:
        print(f'\nRUN {test}', flush=True)
        subprocess.run([sys.executable, str(ROOT / test)], cwd=ROOT, check=True, timeout=120)
    if args.contract:
        import yaml
        from openapi_spec_validator import validate
        validate(yaml.safe_load((ROOT / 'contracts/backend-v1/openapi.yaml').read_text()))
        subprocess.run([sys.executable, str(ROOT / 'bridge/selftest.py')], cwd=ROOT, check=True, timeout=120)
    print('\nALL PROJECT CHECKS PASSED', flush=True)


if __name__ == '__main__':
    main()
