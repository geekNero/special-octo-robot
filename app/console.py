from rich.console import Console
from rich.style import Style
from rich.table import Table

from . import console_helper
from .views import ACCENT, SYMBOL


def print_legend():
    text_style = Style(color="#FFFFFF")
    console = Console()
    table = Table(title="Priority Legend", highlight=True, leading=True)
    table.add_column("Unicode Character", justify="center", style="white")
    table.add_column("Value", justify="center", style="white")
    table.add_row(
        f"[{console_helper.get_priority_color(0)}]●",
        f"[{text_style}]No Priority Level",
    )
    for i in range(1, 6):
        table.add_row(
            f"[{console_helper.get_priority_color(i)}]●",
            f"[{text_style}]Priority level: {i}",
        )
    console.print(table)
    console.rule()
    table = Table(title="Task Properties Legend", highlight=True, leading=True)
    table.add_column("Unicode Character", justify="center", style="white")
    table.add_column("Value", justify="center", style="white")
    table.add_row("[#FFFFFF]►", f"[{text_style}]Has description")
    table.add_row("1/3", "1 of 3 direct subtasks completed")
    table.add_row("▰▰▱▱▱", "Progress on direct subtasks")
    table.add_row("Σ", "Time on this task and all its descendants")
    for status, symbol in SYMBOL.items():
        table.add_row(f"[{ACCENT[status]}]{symbol}", status.value)
    console.print(table)


def print_tables(tables, current_table):
    console = Console()
    table = Table(title="Task Lists", highlight=True, leading=True)
    table.add_column("List Name", justify="center", style="white")
    for table_name in tables:
        if table_name == current_table:
            table.add_row(f"[#FFFFFF][italic]-> {table_name}")
        else:
            table.add_row(f"[#FFFFFF]{table_name}")
    console.print(table)
