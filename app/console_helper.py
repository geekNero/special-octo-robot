"""Priority styles shared by Rich and prompt_toolkit."""

PRIORITY_COLORS = {
    0: "#ffffff",  # Unset
    1: "#afbacc",  # Cool gray
    2: "#62ded2",  # Teal
    3: "#ffdb70",  # Gold
    4: "#ffaf5f",  # Orange
    5: "bold #ff8787",  # Coral
}


def get_priority_color(priority):
    return PRIORITY_COLORS.get(priority, PRIORITY_COLORS[0])
