"""Live display for an interactive host. Redirected launches keep ordinary line output."""
from collections import deque
from threading import Lock, Thread

import psutil
from rich.live import Live
from rich.panel import Panel
from rich.table import Table
from rich.text import Text


class HostConsole:
    def __init__(self, settings, port, viewer):
        self.local_url = f"http://127.0.0.1:{port}/"
        self.compute = f"{settings.compute_mode}  |  CPU worker budget {settings.research_processes}"
        self.phone = "Connecting to Cloudflare" if viewer else "Disabled"
        self.password = ""
        self.events = deque(maxlen=6)
        self.last_fill = "Waiting for a fill in this session"
        self.workers = "Starting"
        self.lock = Lock()
        self.live = Live(self.render(), auto_refresh=False)

    def follow(self, name, stream):
        def read():
            with stream:
                for line in stream:
                    self.record(name, line.rstrip())
            if name == "phone_viewer":
                with self.lock:
                    if not self.phone.startswith("Offline"):
                        self.phone = "Disconnected"
                    self.password = ""

        Thread(target=read, daemon=True).start()

    def record(self, name, line):
        if not line:
            return
        with self.lock:
            if name == "phone_viewer" and line.startswith("Phone viewer | "):
                self.phone = line.removeprefix("Phone viewer | ")
                self.password = ""
            elif name == "phone_viewer" and line.startswith("Session password: "):
                self.password = line.removeprefix("Session password: ")
            elif line != "Username: viewer":
                if name == "trading_worker" and "] PAPER FILL " in line:
                    self.last_fill = line
                self.events.append(line)

    def render(self):
        with self.lock:
            table = Table.grid(padding=(0, 2), expand=True)
            table.add_column(style="bold cyan", no_wrap=True)
            table.add_column(ratio=1)
            table.add_row("Local dashboard", self.local_url)
            table.add_row("Compute", Text(f"{self.compute}  |  Whole PC CPU {psutil.cpu_percent():g}%"))
            table.add_row("Workers", Text(self.workers))
            table.add_row("Phone viewer", Text(self.phone))
            if self.password:
                table.add_row("Viewer login", Text(f"viewer  /  {self.password}"))
            table.add_row("Latest paper fill", Text(self.last_fill))
            table.add_row("Recent activity", Text("\n".join(self.events) or "Waiting for the first update"))
        return Panel(table, title="Project Invest | Paper trading", subtitle="Ctrl+C to stop")
