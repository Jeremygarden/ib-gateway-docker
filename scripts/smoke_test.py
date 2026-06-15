#!/usr/bin/env python3
"""
IB Gateway Smoke Test
=====================
Tests port reachability for IB Gateway without requiring a real IBKR account.
This validates that Docker is running and ports are exposed correctly.

Usage:
    python3 scripts/smoke_test.py                    # Test default paper port
    python3 scripts/smoke_test.py --all              # Test all ports
    python3 scripts/smoke_test.py --host 192.168.1.5 # Remote host
    python3 scripts/smoke_test.py --port 4001        # Specific port
    python3 scripts/smoke_test.py --json             # JSON output

Exit codes:
    0 = All specified ports reachable
    1 = One or more ports unreachable
    2 = Invalid arguments
"""

import argparse
import json
import socket
import sys
import time
from dataclasses import dataclass, asdict
from typing import List, Optional


@dataclass
class PortResult:
    host: str
    port: int
    name: str
    reachable: bool
    latency_ms: Optional[float]
    error: Optional[str]


def check_port(host: str, port: int, timeout: float = 5.0) -> tuple[bool, Optional[float], Optional[str]]:
    """
    Attempt a TCP connection to host:port.
    Returns (reachable, latency_ms, error_message).
    Does NOT require IBKR authentication - pure TCP connect test.
    """
    start = time.monotonic()
    try:
        with socket.create_connection((host, port), timeout=timeout):
            latency_ms = (time.monotonic() - start) * 1000
            return True, round(latency_ms, 2), None
    except socket.timeout:
        return False, None, f"Timeout after {timeout}s"
    except ConnectionRefusedError:
        return False, None, "Connection refused (port not open)"
    except OSError as e:
        return False, None, str(e)


def run_smoke_test(
    host: str,
    ports: List[dict],
    timeout: float = 5.0,
    retries: int = 1,
    retry_delay: float = 2.0,
) -> List[PortResult]:
    """Run TCP smoke tests on a list of ports."""
    results = []

    for port_spec in ports:
        port = port_spec["port"]
        name = port_spec["name"]
        reachable = False
        latency_ms = None
        error = None

        for attempt in range(retries):
            reachable, latency_ms, error = check_port(host, port, timeout)
            if reachable:
                break
            if attempt < retries - 1:
                time.sleep(retry_delay)

        results.append(PortResult(
            host=host,
            port=port,
            name=name,
            reachable=reachable,
            latency_ms=latency_ms,
            error=error,
        ))

    return results


def print_results(results: List[PortResult], json_output: bool = False) -> bool:
    """Print results and return True if all required ports are reachable."""
    if json_output:
        output = {
            "results": [asdict(r) for r in results],
            "all_reachable": all(r.reachable for r in results),
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        print(json.dumps(output, indent=2))
        return output["all_reachable"]

    # Human-readable output
    print("=" * 55)
    print("  IB Gateway Smoke Test")
    print("=" * 55)

    all_ok = True
    for r in results:
        if r.reachable:
            status = "✓ PASS"
            detail = f"{r.latency_ms:.1f}ms"
            color_start = "\033[92m"  # Green
        else:
            status = "✗ FAIL"
            detail = r.error or "Unknown error"
            color_start = "\033[91m"  # Red
            all_ok = False

        color_end = "\033[0m"
        print(f"  {color_start}{status}{color_end}  {r.name:20s}  {r.host}:{r.port:<6}  {detail}")

    print("-" * 55)

    if all_ok:
        print("\033[92m  ✓ ALL PORTS REACHABLE - IB Gateway is up!\033[0m")
    else:
        print("\033[91m  ✗ SOME PORTS UNREACHABLE\033[0m")
        print()
        print("  Troubleshooting:")
        print("  • Start gateway:  docker compose -f docker-compose.yml -f docker-compose.paper.yml up -d")
        print("  • Check status:   docker compose ps")
        print("  • View logs:      docker compose logs ibgateway")
        print("  • IB Gateway may take 60-90s to start")
        print("  • 2FA: Visit http://127.0.0.1:6080 to complete login via VNC")

    print("=" * 55)
    return all_ok


def main():
    parser = argparse.ArgumentParser(
        description="IB Gateway port reachability smoke test",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument("--host", default="127.0.0.1", help="Gateway host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, help="Test a specific port only")
    parser.add_argument("--paper-port", type=int, default=4002, help="Paper trading port (default: 4002)")
    parser.add_argument("--live-port", type=int, default=4001, help="Live trading port (default: 4001)")
    parser.add_argument("--vnc-port", type=int, default=6080, help="VNC port (default: 6080)")
    parser.add_argument("--all", action="store_true", dest="check_all", help="Check all ports (paper, live, VNC)")
    parser.add_argument("--live", action="store_true", help="Include live trading port")
    parser.add_argument("--vnc", action="store_true", help="Include VNC port")
    parser.add_argument("--timeout", type=float, default=5.0, help="Connection timeout seconds (default: 5)")
    parser.add_argument("--retries", type=int, default=1, help="Connection retries (default: 1)")
    parser.add_argument("--retry-delay", type=float, default=2.0, help="Delay between retries in seconds")
    parser.add_argument("--json", action="store_true", dest="json_output", help="Output JSON")
    parser.add_argument("--wait", type=int, default=0, help="Wait N seconds before testing (for container startup)")

    args = parser.parse_args()

    # Build port list
    if args.port:
        ports = [{"port": args.port, "name": f"Custom ({args.port})"}]
    elif args.check_all:
        ports = [
            {"port": args.paper_port, "name": "Paper API"},
            {"port": args.live_port, "name": "Live API"},
            {"port": args.vnc_port, "name": "VNC (noVNC)"},
        ]
    else:
        # Default: just paper port
        ports = [{"port": args.paper_port, "name": "Paper API"}]
        if args.live:
            ports.append({"port": args.live_port, "name": "Live API"})
        if args.vnc:
            ports.append({"port": args.vnc_port, "name": "VNC (noVNC)"})

    # Optional startup wait
    if args.wait > 0:
        if not args.json_output:
            print(f"Waiting {args.wait}s for gateway startup...")
        time.sleep(args.wait)

    # Run tests
    results = run_smoke_test(
        host=args.host,
        ports=ports,
        timeout=args.timeout,
        retries=args.retries,
        retry_delay=args.retry_delay,
    )

    # Print and exit
    all_ok = print_results(results, json_output=args.json_output)
    sys.exit(0 if all_ok else 1)


if __name__ == "__main__":
    main()
