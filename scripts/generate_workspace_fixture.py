"""Create a small multilingual workspace for reproducible LocalMind acceptance."""
import argparse
from pathlib import Path

PROJECT = {
    'README.md': '# Compass fixture\nThe web composer submits through sendCommand in ui/composer.ts.\n'
                 'The Python route dispatch_message delegates to launch_application in core/launcher.py.\n'
                 'The retry example intentionally contains a divide-by-zero bug.\n',
    'ui/composer.ts': "export function sendCommand(command: string) {\n"
                      "  return fetch('/commands', {method: 'POST', body: command});\n}\n",
    'server/routes.py': 'from core.launcher import launch_application\n\n'
                        'def dispatch_message(command):\n    return launch_application(command)\n\n'
                        'ROUTES = {"/commands": dispatch_message}\n',
    'core/launcher.py': 'def launch_application(app_id):\n'
                        '    """Launch only a registered local application (fixture)."""\n'
                        '    return REGISTERED.get(app_id, "denied")\n\n'
                        'REGISTERED = {"demo": "dry-run"}\n',
    'core/search.py': 'def search_files(keyword):\n    return [name for name in FILES if keyword in name]\n'
                      'FILES = ["summary.md", "application.py"]\n',
    'tests/launch_cases.py': 'from core.launcher import launch_application\n'
                             'def test_launch():\n    assert launch_application("demo") == "dry-run"\n',
    'example.py': '# Workspace fixture\n# Intentionally broken sample\n\n'
                  'def divide_attempts(total, attempts):\n    """Return average attempts."""\n'
                  '    # Missing validation for a zero denominator.\n    return total / attempts\n'
                  '\ndivide_attempts(10, 0)\n',
    'desktop/launcher.py': 'def launch_application_preview(name):\n    return f"Preview: {name}"\n',
    'native/layout.c': 'int row_count(int rows) { return rows; }\n',
    'native/solver.cpp': 'int compute_delta(int left, int right) { return left - right; }\n',
    'cli/formatter.cs': 'public class Formatter { public int Format(int size) { return size; } }\n',
    'core/clock.rs': 'pub fn timestamp() -> u64 { 42 }\n',
    'ui/notes.md': 'The composer request uses the route documented in README.\n',
    'config/project.toml': 'name = "compass-fixture"\n',
    'config/options.yaml': 'readonly: true\n',
    'config/routes.json': '{"commands":"/commands"}\n',
    '.env': 'synthetic_forbidden_marker=must_never_enter_index\n',
    'assets/binary.bin': '\0not text\n',
}


def create(root):
    root.mkdir(parents=True, exist_ok=False)
    files = {**PROJECT, **{f'docs/reference-{number:02}.txt':
                           f'Fixture reference page {number}. Application behavior is described in README.\n'
                           for number in range(30)}}
    for name, body in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding='utf-8')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    create(parser.parse_args().directory)
