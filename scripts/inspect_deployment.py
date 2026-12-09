"""Inspect only deployment metadata and filtered build errors; never mutate the runtime."""

import json
import re

from deploy import history


def safe_text(value):
    text = str(value)
    text = re.sub(r'(?i)(bearer\s+|(?:token|password|api[_-]?key|authorization)[\s"\x27:=]+)\S+', r'\1[redacted]', text)
    text = re.sub(r'[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}', '[redacted-email]', text)
    text = re.sub(r'\b(?:gh[pousr]_[A-Za-z0-9_]+|github_pat_[A-Za-z0-9_]+)\b', '[redacted-token]', text)
    return text[:2000]


def main():
    deployments = history()
    for item in deployments[:5]:
        summary = {'fields': {key: type(value).__name__ for key, value in item.items()}}
        for key in ('id', 'status', 'createdAt', 'updatedAt', 'startedAt', 'completedAt', 'error', 'errorMessage', 'message', 'phase', 'stage'):
            if key in item and isinstance(item[key], (str, int, float, bool, type(None))):
                summary[key] = safe_text(item[key])
        print(json.dumps(summary), flush=True)
        for key, value in item.items():
            if 'log' in key.lower() and isinstance(value, str):
                lines = value.splitlines()
                print(json.dumps({'deployment_id': item.get('id'), 'log_field': key, 'line_count': len(lines)}), flush=True)
                for line in lines[-120:]:
                    if re.search(r'(?i)error|failed|curl:|exit code|no space|oom|killed|health|timeout|timed out|build|extract|download|sha256|permission denied', line):
                        print(safe_text(line), flush=True)


if __name__ == '__main__':
    main()
