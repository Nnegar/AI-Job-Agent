"""Initialize the current canonical schema; safe to import and rerun."""
import sys
from pathlib import Path
PROJECT_ROOT=Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0,str(PROJECT_ROOT))
from database.initialize import initialize_database


def main():
    print(f'Database schema ready: {initialize_database()}')


if __name__ == '__main__':
    main()
