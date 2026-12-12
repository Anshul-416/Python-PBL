"""CampusOS room allocator: department-aware hybrid allocation with lab specialization."""
import csv
import uuid
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent
DATA = BASE / "data"
ROOMS = DATA / "rooms.csv"
REQUIREMENTS = DATA / "requirements.csv"
ALLOCATIONS = DATA / "allocation.csv"

ROOM_FIELDS = ["name","department","type","specialization","capacity","availability"]
REQ_FIELDS = ["request_id","department","sem_section","subject","type","specialization","capacity","timing","date"]
ALLOC_FIELDS = ["request_id","department","sem_section","subject","type","specialization","timing","date","room","roll_nos","room_capacity","class_capacity","allocated_at","allocation_tier"]

def ensure_file(path, fields):
    DATA.mkdir(parents=True, exist_ok=True)
    if not path.exists() or path.stat().st_size == 0:
        with path.open("w", newline="", encoding="utf-8") as f:
            csv.writer(f).writerow(fields)

def ensure_csv_files():
    ensure_file(ROOMS, ROOM_FIELDS)
    ensure_file(REQUIREMENTS, REQ_FIELDS)
    ensure_file(ALLOCATIONS, ALLOC_FIELDS)

def read_csv(path):
    with path.open("r", newline="", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))

def append_csv(path, fields, row):
    new = not path.exists() or path.stat().st_size == 0
    with path.open("a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        if new: writer.writeheader()
        writer.writerow(row)

def parse_time(value):
    parts = [x.strip() for x in value.replace("–", "-").split("-")]
    if len(parts) != 2: raise ValueError("Use time range like 03:00 PM - 04:00 PM.")
    a = datetime.strptime(parts[0], "%I:%M %p")
    b = datetime.strptime(parts[1], "%I:%M %p")
    start, end = a.hour*60+a.minute, b.hour*60+b.minute
    if end <= start: raise ValueError("End time must be later than start time.")
    return start, end

def clean_date(value):
    return datetime.strptime(value.strip(), "%d/%m/%Y").strftime("%d/%m/%Y")

def overlaps(date1, time1, date2, time2):
    if clean_date(date1) != clean_date(date2): return False
    a,b = parse_time(time1); c,d = parse_time(time2)
    return a < d and c < b

def validate_requirement(raw):
    required = ["department","sem_section","subject","type","specialization","capacity","timing","date"]
    for key in required:
        if not str(raw.get(key, "")).strip(): raise ValueError(f"Missing {key}.")
    typ = raw["type"].strip().title()
    if typ not in ("Theory","Lab"): raise ValueError("Class type must be Theory or Lab.")
    capacity = int(raw["capacity"])
    if capacity <= 0: raise ValueError("Capacity must be positive.")
    parse_time(raw["timing"])
    return {
        "request_id": str(raw.get("request_id") or uuid.uuid4().hex[:12]),
        "department": raw["department"].strip().upper(),
        "sem_section": raw["sem_section"].strip(),
        "subject": raw["subject"].strip(),
        "type": typ,
        "specialization": raw["specialization"].strip().title(),
        "capacity": capacity,
        "timing": raw["timing"].strip(),
        "date": clean_date(raw["date"])
    }

def load_rooms():
    result = []
    for row in read_csv(ROOMS):
        try: capacity = int(row["capacity"])
        except (ValueError, KeyError): continue
        if capacity > 0:
            result.append({
                "name": row["name"].strip(),
                "department": row["department"].strip().upper(),
                "type": row["type"].strip().title(),
                "specialization": row["specialization"].strip().title(),
                "capacity": capacity,
                "availability": row["availability"].strip().title()
            })
    return result

def room_is_free(room, req, allocations):
    for old in allocations:
        if old.get("room") == room["name"]:
            if overlaps(req["date"], req["timing"], old["date"], old["timing"]):
                return False
    return True

def select_room_combination(candidates, count):
    """Smallest adequate single room; otherwise minimum-waste multi-room subset."""
    candidates = sorted(candidates, key=lambda r:(r["capacity"], r["name"]))
    singles = [r for r in candidates if r["capacity"] >= count]
    if singles: return [singles[0]]
    dp = {0: []}
    for room in candidates:
        updated = dict(dp)
        for total, chosen in dp.items():
            new_total = total + room["capacity"]
            proposal = chosen + [room]
            old = updated.get(new_total)
            if old is None or (len(proposal), [x["name"] for x in proposal]) < (len(old), [x["name"] for x in old]):
                updated[new_total] = proposal
        dp = updated
    valid = [(total, rooms) for total, rooms in dp.items() if total >= count and rooms]
    if not valid: return []
    return min(valid, key=lambda x:(x[0]-count, len(x[1]), [r["capacity"] for r in x[1]]))[1]

def eligible_room(room, req):
    if room["availability"] != "Available" or room["type"] != req["type"]:
        return False
    # A theory room is generic; laboratory rooms must match the requested specialization.
    if req["type"] == "Lab" and room["specialization"] != req["specialization"]:
        return False
    return True

def allocate_one(raw):
    req = validate_requirement(raw)
    allocations = read_csv(ALLOCATIONS)
    if any(x.get("request_id") == req["request_id"] for x in allocations):
        return False, f"Already processed request {req['request_id']}."

    rooms = [r for r in load_rooms() if eligible_room(r, req) and room_is_free(r, req, allocations)]
    own = [r for r in rooms if r["department"] == req["department"]]
    shared = [r for r in rooms if r["department"] != req["department"]]

    # Hybrid policy: exhaust suitable home-department rooms first.
    selected = select_room_combination(own, req["capacity"])
    tier = "Home department"
    if not selected:
        selected = select_room_combination(shared, req["capacity"])
        tier = "Shared department"
    if not selected:
        return False, (
            f"No suitable {req['type']} room combination available for "
            f"{req['department']} / {req['specialization']} at this date and time."
        )

    remaining, next_roll = req["capacity"], 1
    now = datetime.now().strftime("%d/%m/%Y %I:%M:%S %p")
    details = []
    for room in selected:
        if remaining <= 0: break
        number = min(room["capacity"], remaining)
        # 'to' prevents Excel interpreting ranges such as 1-72 as dates.
        roll_range = f"{next_roll} to {next_roll + number - 1}"
        append_csv(ALLOCATIONS, ALLOC_FIELDS, {
            **req,
            "room": room["name"],
            "roll_nos": roll_range,
            "room_capacity": room["capacity"],
            "class_capacity": req["capacity"],
            "allocated_at": now,
            "allocation_tier": tier
        })
        details.append(f"{room['name']} (rolls {roll_range})")
        next_roll += number
        remaining -= number
    if remaining:
        return False, "Internal allocation error: selected rooms did not cover the class capacity."
    return True, f"{tier}: " + "; ".join(details)

def add_requirement(raw):
    req = validate_requirement(raw)
    if any(x.get("request_id") == req["request_id"] for x in read_csv(REQUIREMENTS)):
        raise ValueError("Duplicate request ID.")
    append_csv(REQUIREMENTS, REQ_FIELDS, req)
    return req["request_id"]

def allocate_pending():
    rows = read_csv(REQUIREMENTS)
    # Small classes first to preserve larger rooms for larger classes.
    rows.sort(key=lambda r: int(r.get("capacity", 0) or 0))
    results = []
    for row in rows:
        try: results.append(allocate_one(row))
        except (ValueError, KeyError) as error: results.append((False, str(error)))
    return results

if __name__ == "__main__":
    ensure_csv_files()
    outcomes = allocate_pending()
    if not outcomes: print("No faculty requirements found.")
    for ok, message in outcomes:
        print(("ALLOCATED: " if ok else "NOT ALLOCATED: ") + message)
