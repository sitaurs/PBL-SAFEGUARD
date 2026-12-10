"""Match helmet/vest detections to people.

Simplified geometry, not the full detection_filters.py logic of sitaurs/pbl-ppe:
a helmet belongs to a person when its centre lies in the top 35 % of the
person box (widened by 10 % each side), a vest when its centre lies between
20 % and 80 % of the box height. Negative classes (no_helmet, no_vest), if a
model has them, mark the item as missing.
"""


def _centre(box):
    x1, y1, x2, y2 = box
    return (x1 + x2) / 2, (y1 + y2) / 2


def _inside(point, region):
    x, y = point
    x1, y1, x2, y2 = region
    return x1 <= x <= x2 and y1 <= y <= y2


def assess(persons, ppe):
    people = []
    for x1, y1, x2, y2, conf in persons:
        w, h = x2 - x1, y2 - y1
        head = (x1 - 0.1 * w, y1 - 0.1 * h, x2 + 0.1 * w, y1 + 0.35 * h)
        torso = (x1, y1 + 0.2 * h, x2, y1 + 0.8 * h)
        found = set()
        for name, bx1, by1, bx2, by2, _ in ppe:
            centre = _centre((bx1, by1, bx2, by2))
            if name in ('helmet', 'no_helmet') and _inside(centre, head):
                found.add(name)
            elif name in ('vest', 'no_vest') and _inside(centre, torso):
                found.add(name)
        helmet = 'helmet' in found and 'no_helmet' not in found
        vest = 'vest' in found and 'no_vest' not in found
        status = 'ok' if helmet and vest else 'no_vest' if helmet else 'no_helmet' if vest else 'no_apd'
        people.append({'box': [x1, y1, x2, y2], 'conf': conf, 'helmet': helmet, 'vest': vest, 'status': status})
    return people


def summary(people):
    counts = {'persons': len(people), 'ok': 0, 'no_helmet': 0, 'no_vest': 0, 'no_apd': 0}
    for person in people:
        counts[person['status']] += 1
    counts['violations'] = counts['persons'] - counts['ok']
    return counts
