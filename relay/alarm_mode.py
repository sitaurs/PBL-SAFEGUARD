"""Persistent gateway-wide buzzer silence; never changes detection or incident state."""
import json
import logging
import os
from pathlib import Path

class AlarmMode:
    def __init__(self, path):
        self.path = Path(path)
        self.silent = False
        self.error = None
        try:
            data = json.loads(self.path.read_text(encoding='utf-8'))
            if not isinstance(data, dict) or type(data.get('silent')) is not bool:
                raise ValueError('invalid silent state')
            self.silent = data['silent']
        except FileNotFoundError:
            pass
        except (OSError, ValueError, TypeError):
            # A damaged saved preference must not unexpectedly enable a buzzer.
            self.silent = True
            self.error = 'SAVED_MODE_UNREADABLE'
            logging.getLogger('relay').warning('Saved alarm mode unreadable; buzzer held silent')

    def save(self, silent):
        if type(silent) is not bool:
            raise ValueError('silent must be boolean')
        tmp = self.path.with_name(self.path.name + '.tmp')
        with open(tmp, 'w', encoding='utf-8', opener=lambda p, flags: os.open(p, flags, 0o600)) as f:
            f.write(json.dumps({'silent': silent}) + '\n')
            f.flush()
            os.fsync(f.fileno())
        tmp.replace(self.path)
        self.silent, self.error = silent, None

    def status(self):
        return {'silent': self.silent, 'error': self.error}

    def filter(self, message):
        if self.silent and message.get('type') == 'alarm' and message.get('action') == 'start':
            # Send an actual STOP and retain its correlation ID. The cloud must
            # receive the real node ACK, not a fabricated "alarm applied" ACK.
            return {**message, 'action': 'stop', 'reason': 'mode silent SGSM'}, True
        return message, False
