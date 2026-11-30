"""Command-line refresh used by the daily GitHub Actions job (and runnable by hand: python refresh.py).
Exit code 0 only when every series passed validation; 1 otherwise (state is still saved so failures are recorded)."""
import sys
import monitor as m

if __name__ == "__main__":
    state = m.load_state()
    state, entry = m.refresh(state, trigger=sys.argv[1] if len(sys.argv) > 1 else "scheduled")
    m.save_state(state)
    print(f"{entry['time']}  outcome={entry['outcome']}")
    for sid, r in entry["series"].items():
        print(f"  {sid:13s} {r['result']:9s} latest={r.get('latest') or r.get('kept_latest')} {r.get('detail', '')}")
    sys.exit(0 if entry["outcome"].startswith("SUCCESS") else 1)
