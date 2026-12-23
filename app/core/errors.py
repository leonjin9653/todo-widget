class TaskError(ValueError):
    """A request the rules don't allow, e.g. an unknown task id.

    The message is shown to the AI, so it should say what went wrong and
    what to do next ("task 42 not found; call list_tasks to see task ids").
    """
