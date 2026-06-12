import subprocess

import requests
from rich.console import Console
from rich.panel import Panel

console = Console()
BASE_URL = "http://127.0.0.1:9120/api"

def print_header(title):
    console.print(Panel(f"[bold cyan]{title}[/bold cyan]", width=80))

def prompt_verification(prompt):
    while True:
        ans = console.input(f"\n[bold yellow]👉 {prompt} (y/n): [/bold yellow]").lower()
        if ans in ['y', 'yes']:
            return True
        elif ans in ['n', 'no']:
            return False

def check_endpoint(endpoint, method="GET", payload=None):
    try:
        if method == "GET":
            r = requests.get(f"{BASE_URL}{endpoint}", timeout=2)
        else:
            r = requests.post(f"{BASE_URL}{endpoint}", json=payload, timeout=2)
        return r.json()
    except Exception as e:
        console.print(f"[red]Error contacting {endpoint}: {e}[/red]")
        return None

def main():
    print_header("Phase VISIBILITY - Manual UI Validation")
    console.print("Ensure the Anion Tauri App and HTTP Bridge are running.")
    input("Press Enter when ready to begin...")

    results = {}

    # 1. Focus Page
    print_header("1. Focus Page & Current Work")
    console.print("Backend check: Requesting deep context...")
    ctx = check_endpoint("/deep_context")
    if ctx and ctx.get("ok"):
        console.print("[green]✓ Deep context API responding[/green]")
    else:
        console.print("[red]✗ Deep context API failed[/red]")

    results["focus_current_work"] = prompt_verification("Open 'Focus' tab. Do you see the Context header with Thread/Goal/Context data?")

    # 2. Explore Page
    print_header("2. Explore Page & Semantic Paths")
    console.print("Backend check: Requesting semantic threads...")
    th = check_endpoint("/threads")
    if th and th.get("ok"):
        console.print(f"[green]✓ Threads API responding with {len(th.get('data', {}).get('threads', []))} threads[/green]")

    results["explore_paths"] = prompt_verification("Open 'Explore' tab. Do you see Semantic Threads correctly listed and searchable?")

    # 3. Goals
    print_header("3. Goals & Threads")
    console.print("Creating a test goal via backend...")
    res = check_endpoint("/goal/add", "POST", {"title": "Test Goal for VISIBILITY", "description": "Manual validation test", "priority": 5})
    if res and res.get("ok"):
        console.print("[green]✓ Goal created successfully[/green]")

    results["goals_linked"] = prompt_verification("Open 'Control' or 'Continue' tab. Do you see the new 'Test Goal for VISIBILITY'?")

    # 4. Continuity
    print_header("4. Continue Page & Continuity")
    console.print("Backend check: Requesting continuity data...")
    cont = check_endpoint("/continuity")
    if cont and cont.get("ok"):
        console.print(f"[green]✓ Continuity API responding with {len(cont.get('data', {}).get('entries', []))} items[/green]")

    results["continue_updates"] = prompt_verification("Open 'Continue' tab. Are continuity cards (Memory/Unfinished work) visible?")

    # 5. Snapshots & Time Travel
    print_header("5. Snapshots & Time Travel")
    console.print("Creating a UI checkpoint snapshot...")
    snap = check_endpoint("/snapshot/create", "POST", {"label": "Manual Validation Checkpoint"})
    if snap and snap.get("ok"):
        console.print("[green]✓ Snapshot created successfully[/green]")

    results["time_travel"] = prompt_verification("Open 'Control' tab. Under 'Time Travel', do you see the 'Manual Validation Checkpoint'?")

    # 6. Triage & Cleanup
    print_header("6. Triage & Resource Control")
    console.print("Triggering test triage issues...")
    subprocess.run(["python3", "system/trigger_test_suggestions.py"], capture_output=True)
    console.print("[green]✓ Triage test data generated[/green]")

    results["triage_cleanup"] = prompt_verification("Check 'Control' and 'Focus' tab. Do you see triage cleanup cards with Fix/Ignore buttons?")

    # 7. Doctor Readiness
    print_header("7. Doctor & System Readiness")
    results["doctor_readiness"] = prompt_verification("On the 'Control' tab, do you see the 'System Readiness' card with real API check percentages?")

    # 8. Companion Feedback & Pinned Files
    print_header("8. Companion Feedback & Pinned Files")
    results["pinned_files"] = prompt_verification("On the 'Focus' chat, can you see pinned files (if any) and a feedback toast when you click Fix/Ignore on a suggestion?")

    # Summary
    print_header("Validation Summary")
    passed = sum(1 for v in results.values() if v)
    total = len(results)

    for k, v in results.items():
        status = "[green]PASS[/green]" if v else "[red]FAIL[/red]"
        console.print(f"{k.ljust(25)} : {status}")

    console.print(f"\nFinal Score: {passed}/{total} ({(passed/total)*100:.0f}%)")

    if passed == total:
        console.print("\n[bold green]🚀 Phase VISIBILITY Manual Validation Fully Passed![/bold green]")
    else:
        console.print("\n[bold yellow]⚠️ Some checks failed. Review the UI components.[/bold yellow]")

if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        console.print("\n[yellow]Validation aborted.[/yellow]")
