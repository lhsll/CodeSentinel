def run_report(count, rows=[]):
    rows.append(count)
    return rows


def has_value(text):
    return text != None


def legacy_cleanup(items):
    for i in range(len(items)):
        if items[i] == None:
            del items[i]
    return items
