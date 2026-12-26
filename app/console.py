from rich.console import Console
from rich.style import Style
from rich.table import Table
from rich.text import Text
from rich.tree import Tree

from . import console_helper


def get_table(tasks, plain=False):
    table = Table(title="Tasks", highlight=True, leading=True)
    table.add_column("Priority", justify="center", style="white")
    table.add_column("Task", justify="left", style="white")
    table.add_column("Status", justify="center", style="white")
    table.add_column("Deadline", justify="center", style="white")
    table.add_column("Label", justify="center", style="white")
    table.add_column("Time Spent", justify="center", style="white")
    table.add_column("Properties", justify="center", style="white")
    text_style = Style(color="#FFFFFF")
    bold_text_style = Style(color="#FFFFFF", bold=True)
    none_style = Style(color="magenta")
    for task in tasks:
        properties = []
        if task["description"] and task["description"] not in [
            "None",
            "No given description",
        ]:
            if plain:
                properties.append("Description")
            else:
                properties.append("►")
        if task["subtasks"] > 0:
            if plain:
                properties.append("Subtasks")
            else:
                properties.append("|☰")

        table.add_row(
            (
                f"[{console_helper.get_priority_color(task['priority'])}]{task['priority']}"
                if not plain
                else f"[{text_style}]{task['priority']}"
            ),
            Text(task["title"]),
            f"[{console_helper.get_status_color(task['status'])}][italic]{task['status']}",
            task["deadline"],
            Text(
                task["label"],
                style=bold_text_style if task["label"] != "None" else none_style,
            ),
            f"{task['time_spent']}m",
            f"[{text_style}]{','.join(properties)}",
        )
    return table


def print_tasks(tasks, file, table, tree=False, root_id=None):
    console = Console(file=file)
    if not tree:
        table_view = get_table(tasks, plain=file is not None)
        # Keep the deadline and minutes legible in an 80-column terminal.
        if console.width < 88 and console.measure(table_view).maximum >= console.width:
            table_view.padding = (0, 0, 0, 0)
        console.print(table_view)
        return

    # Build nodes before attaching children. Sorting can put a child first.
    nodes = {}
    for task in tasks:
        label = Text.assemble(
            (f" {task['title']}\n", "italic bold"),
            ("Priority: ", "dim"),
            (
                f"{task['priority']} ",
                console_helper.get_priority_color(task["priority"]),
            ),
            (f"| {task['deadline']} | ", "dim"),
            (
                f"{task['status']} ",
                console_helper.get_status_color(task["status"]) + " dim",
            ),
            (f"| {task['label']} | {task['time_spent']}m\n", "dim"),
        )
        nodes[task["id"]] = Tree(label, guide_style="yellow")

    root = (
        nodes[root_id]
        if root_id is not None
        else Tree(Text(f"\n{table}\n", style="bold"), guide_style="bold blue")
    )
    for task in tasks:
        if task["id"] != root_id:
            nodes.get(task["parent_id"], root).children.append(nodes[task["id"]])
    console.print(root)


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
    table.add_row("[#FFFFFF]|☰", f"[{text_style}]Has subtasks")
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
