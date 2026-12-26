# Power command reconciler

A backend component that helps a Power Operations user understand the current state and history of control commands. It
reconciles command, controller event and telemetry records from a distributed system into one view of each site. The
records can be duplicated, late, out of order, incomplete or conflicting.

## Setup

Requires Python 3.12 or later.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -e '.[dev]'

# run reconciler to generate output
power-command-reconciler examples/sample_scenario.json --config examples/sites.json

# run tests
pytest
```

- **Input:** `examples/sample_scenario.json` (the records) and `examples/sites.json` (the settings).
- **Output:** `output/board.html` (the operator view) and `output/state.json` (the structured output).
- **Tests:** `tests/` has the same structure as `src/` and its own records and settings, so the scenario file can be
  replaced.

## Example

![The board](examples/board.png)

How the imperfect records in the supplied scenario are interpreted:

| Records | Interpretation |
|---|---|
| `req-001`, `req-002` have the same `idempotency_key` | One command that was submitted more than once |
| `ctl-007`, `tm-002` were delivered more than once | Each is counted once |
| `ctl-003`, `ctl-004`: the controller was offline from 14:04:45 to 14:06:00 | It was offline at the `effective_at` of the 8,000 kW command (14:05:00). `state.json` lists this in the `uncertainties` of the command |
| `ctl-005` to `ctl-007`: after the reconnect, the controller retrieved, accepted and applied the 8,000 kW command | It was applied at 14:06:40, 100 s after `effective_at`. The timeout is 90 s (`apply_timeout_seconds` of `ctrl-rwc-01` in `sites.json`), so it is overdue |
| `ctl-012`: an `applied` event of the 8,000 kW command, received after the 7,500 kW command was applied | Its `occurred_at` (14:07:00) is before the 7,500 kW command was applied (14:15:35), so the controller did not return to 8,000 kW. With an `occurred_at` after 14:15:35, the 7,500 kW command would have the discrepancy `out_of_sync` |
| `tm-003`, `tm-005` were received 150 s and 17 min late | They are placed at their `observed_at`, so the current power is still `tm-004` |
| `tm-004` is 7,520 kW and 150 s old | It is within the tolerance of 1 % (`power_tolerance_percent`), but older than 120 s (`telemetry_stale_after_seconds`), so the current power is stale |

The site is yellow because its current power is stale, although its current command (7,500 kW) is green. The overdue
8,000 kW command does not affect the site color, because it was replaced at 14:15:00.

The structured output for this board is [`examples/state.json`](examples/state.json).

## State transitions and settings

**Every site, and every controller of a site, can have custom settings, including its own states.** They are in one
file, [`examples/sites.json`](examples/sites.json), which `config.py` reads and validates. The code contains no command
state, transition, event name or threshold (`test_names_of_the_states_have_no_meaning_in_the_code`).

```json
{
  "controller_id": "default",
  "apply_timeout_seconds": 60,
  "event_names": {
    "controller_connected": "connected",
    "controller_disconnected": "disconnected",
    "command_retrieved": "retrieved",
    "command_accepted": "accepted",
    "command_applied": "applied"
  },
  "transitions": {
    "requested": ["retrieved"],
    "retrieved": ["retrieved", "accepted"],
    "accepted": ["applied"],
    "applied": ["applied"]
  },
  "applied_state": "applied"
}
```

- **`transitions`:** the command states in order, and the states that can follow each one. A new command has the first
  state. `retrieved` can follow `retrieved`, because a controller can retrieve a command more than once after a
  reconnect.
- **`event_names`:** the state that each event type reports, so that controllers with different event types use the same
  rules.
- **`applied_state`:** the state in which the controller enforces the limit.
- **Overrides:** the entry `default` has all settings, and a site or a controller lists only those that differ, such as
  the timeout of 90 s for `ctrl-rwc-01`.
- **Validation:** a missing, misspelled or inconsistent setting is an error at startup.

The default values are assumptions, because the scenario does not specify them:

| Rule | Setting | Default | Meaning |
|---|---|---|---|
| Apply timeout | `apply_timeout_seconds` | 60 | timeout for a command to be `applied` after it becomes effective, measured by the `occurred_at` of the event |
| Telemetry freshness | `telemetry_stale_after_seconds` | 120 | age (`as_of` - `observed_at`) at which the current power becomes stale |
| Target tolerance | `power_tolerance_percent` | 1 | percentage by which the power can exceed the limit |
| Clock skew | `clock_skew_allowance_seconds` | 5 | time by which `occurred_at` or `observed_at` can be later than `received_at`, because the clocks of two systems differ |

**Reason for this design:** I assume that a site can have several controllers, that controllers of different
manufacturers can report different steps, and that response times can differ between sites. With these settings, a new
site, controller or state needs no code change, and the thresholds can be
[tuned from historical data](#tuning-from-historical-data).

## Data model

**Records** (`domain/records.py`) are the immutable input and the source of truth.

| Type | Identified by | Authoritative for |
|---|---|---|
| `CommandRecord` | `idempotency_key`. The `request_id` is not used to compare commands | the limit (`target_max_power_kw`) and when it applies |
| `EventRecord` | `event_id`. Its `command_ref` is the `idempotency_key` of the command | what the controller did, and its connection status (`connected` or `disconnected`) |
| `MeasurementRecord` | `measurement_id` | the power of the whole site |

**Site state** is the output: a `SiteState` object that `reconcile` returns and the program serializes to
`output/state.json`. It is derived only from the records, the settings and `as_of`, so it can always be recomputed. This
excerpt of `examples/state.json` shows its structure and types:

```jsonc
{
  "sites": [{                                        // SiteState
    "site_id": "dc-rwc-01",
    "as_of": "2026-08-12T14:18:30Z",
    "severity": "warning",
    "limit_kw": 7500.0,
    "current_power": {                               // CurrentPower
      "measurement": { "measurement_id": "tm-004", "power_kw": 7520.0 },
      "age_seconds": 150.0,
      "stale": true
    },
    "controllers": [{                                // Controller
      "controller_id": "ctrl-rwc-01",
      "connection": "connected",
      "commands": [{                                 // Command
        "records": [{                                // CommandRecord
          "id": "req-001",
          "idempotency_key": "power-event-204:dc-rwc-01:v1",
          "target_max_power_kw": 8000.0
        }],
        "state": "applied",
        "severity": "critical",
        "effective_from": "2026-08-12T14:05:00Z",
        "effective_until": "2026-08-12T14:15:00Z",
        "history": [                                 // HistoryEntry
          { "at": "2026-08-12T14:06:30Z", "event": "overdue", "record_id": null },
          { "at": "2026-08-12T14:06:40Z", "event": "applied", "record_id": "ctl-007" }
        ],
        "uncertainties": [                           // Uncertainty
          { "code": "offline_at_start", "record_id": "ctl-003" }
        ]
      }]
    }],
    "record_outcomes": [                             // RecordOutcome
      { "kind": "command", "record_id": "req-002", "outcome": "duplicate" }
    ]
  }]
}
```

| Type | Module | Description |
|---|---|---|
| `SiteState`, `Controller` | `domain/site.py` | one site at one `as_of`, with the connection status and the commands of each controller |
| `Command` | `domain/command.py` | one command: the command records with the same `idempotency_key`, without duplicates |
| `HistoryEntry` | `domain/command.py` | a command state with the `record_id` (`request_id` or `event_id`) of the record that reported it, or a discrepancy, which has no record because it is computed |
| `Discrepancy` | `domain/command.py` | a mismatch between a command and the other records. It is separate from the command state, because a command can be both `applied` and `overdue` |
| `Uncertainty` | `domain/command.py` | something that the records do not prove, listed in `state.json` but not on the board |
| `RecordOutcome` | `domain/records.py` | `used`, `duplicate`, or the reason why a record was not used |

**Timestamps**

- `occurred_at` (events) and `observed_at` (measurements): when it happened at the site, which defines the order.
- `received_at`: when the backend received the record.
- `as_of`: the timestamp for which the site state is computed, read from the scenario file here and set to the current
  time in a live system.

## Reconciliation rules

`reconcile(records, settings, as_of)` in `reconciliation/reconciler.py` is a pure function with no side effects. It
computes the site state from all records instead of updating the previous one, because a late record can change an
earlier part of the history. The cost therefore grows with the number of records (see
[limitations](#known-limitations-and-improvements)). `timeline` calls `reconcile` for each timestamp at which the site
state can change, for **Replay** on the board.

**Validation** (`reconciliation/validate_records.py`)

- Events and measurements with the same ID count as one. If their content is different, none is used, because nothing
  shows which one is correct.
- A record is not used if `occurred_at` or `observed_at` is later than `received_at` by more than the clock skew,
  because its position in the history is unknown.
- A record is also not used if it belongs to another site, if a field is missing or has the wrong type (checked in
  `scenario.py`), or if its event type is not in `event_names` or its `command_ref` matches no command (checked in
  `track_commands.py`). The program prints a warning for each of these records, and `state.json` has the
  outcome of every record.

**Command state** (`reconciliation/track_commands.py`)

- The **effective interval** is from `effective_at` to `expires_at`, or from `received_at` if that is later, because a
  controller cannot retrieve a command that the backend does not have.
- It ends early only when a command that names it in `replaces_idempotency_key` becomes effective. A later timestamp or
  a `v2` in the key does not prove a replacement.
- An event changes only the command in its `command_ref`. A command can skip a state, because the event of that state
  can be late, and the skip is recorded as an uncertainty.

**Order** (in memory, with `sorted`)

- Events are sorted by `occurred_at` in `reconciler.py`, measurements by `observed_at` in `check_power.py`, and command
  records by `received_at` in `track_commands.py`. Equal timestamps are sorted by content and ID.
- A late measurement therefore appears at its `observed_at` in the chart when the site state is next computed.

**Extension**

| Change | Where |
|---|---|
| Site, controller, state, transition, event type or threshold | `sites.json` only |
| Discrepancy | `Discrepancy`, one condition in `check_commands.py`, and its label in `sites.json` |
| Another type of command | a field in `CommandRecord`, a comparison in `check_power.py` and its display in `board.js` |
| Input format | `parse_records` in `scenario.py` |

## Operational meaning

`check_commands.py` and `check_power.py` compute the severity of each command and of the current power:

| Severity | Condition | Meaning for the operator |
|---|---|---|
| Red | `overdue`: the command was not `applied` within the timeout | There is no proof that the limit was enforced in time. The acknowledgment can also be late or missing |
| Red | `conflict`: two commands of a controller are effective and neither replaces the other, or one `idempotency_key` has different content | The valid limit is unknown. None is selected, because a wrong limit would look like a correct one |
| Red | `out_of_sync`: the controller applied another command during the effective interval | The controller probably enforces a different limit |
| Red | The current power is not stale and is over the limit plus the tolerance | The site exceeds the limit, even if the controller reports the command as `applied` |
| Yellow | The command is effective, but not `applied` yet, or it ended without being `applied` | There is no acknowledgment |
| Yellow | The current power is stale or missing, or was measured under a previous limit | It is unknown whether the site is within the limit |
| Green | The command was `applied` within the timeout, or the current power is within the limit | The controller acknowledged the command, or the meter shows a power within the limit |
| Grey | The command is not effective yet, or was replaced before that | The command does not limit the site at this time |

- The severity of a site is the highest severity of its effective commands and its current power, in the order red,
  yellow, green, grey.
- The limit of a site is the lowest effective limit of its controllers, because the meter measures the whole site.
- Each measurement is compared with the limit at its `observed_at`.
- A discrepancy stays in the history, so a command that was applied late remains red. It is removed only if a late
  record disproves it, such as an `applied` event with an `occurred_at` before the timeout.

## Guarantees and invariants

| Guarantee | How | Test |
|---|---|---|
| **Deterministic:** the same records, settings and `as_of` give the same site state | pure function | `test_reconcile_is_a_pure_function` |
| **Order-independent:** the order of arrival has no effect | records are sorted by timestamp, content and ID | `test_order_of_the_records_does_not_matter` |
| **Idempotent:** duplicates do not change the site state, except that `record_outcomes` lists them | records are compared by the identifiers in the data model | `test_duplicates_change_only_the_record_outcomes` |
| **Point-in-time correct:** the site state at `as_of` has only what was known then | records with `received_at` > `as_of` are excluded. Example: a measurement of 14:05 that was received at 14:08 is not in the site state of 14:07 | `test_past_state_does_not_use_records_received_later` |
| **Forward-only:** a command never returns to an earlier state | `config.py` rejects such a transition, and `track_commands.py` ignores such an event and records an uncertainty | `test_command_never_moves_backwards` |
| **Complete:** no record is dropped without an outcome | each step adds a `RecordOutcome` | `test_every_record_has_an_outcome` |
| **Isolated:** a malformed record does not affect the others | records are parsed one at a time | `test_malformed_record_does_not_stop_the_others` |

## Assumptions

- **At-least-once delivery:** a record can be duplicated or late, but it arrives eventually.
- **Idempotency:** the sender uses a new `idempotency_key` for each new command. The controller returns this key in
  `command_ref`, so I assume that it also uses the key to ignore a command that it already applied.
- **Controllers:** each command is for one controller.
- **Clocks:** the clocks of the backend, controllers and meters are synchronized. Commands and events are matched by
  key, but the timeout and the freshness compare timestamps from different systems. All timestamps have a time zone.
- **`received_at` of a command:** when the backend received it from the sender, not when the controller received it.
- **Replacement is final:** a replaced command does not become effective when its replacement expires.
- **`baseline_power_kw`** is only displayed, because the limit is an absolute maximum.

## What cannot be determined

- **A lost record.** Records have no sequence number, so a lost record looks like a late one.
- **A repeated execution.** `command_ref` identifies the command, but not the execution. A second `applied` event with a
  new `event_id` can be a repeated acknowledgment, as assumed, or a repeated execution.
- **The cause of a change in power.** Telemetry has only the total power of the site, so `applied` always needs an event
  and is never derived from telemetry.
- **The power between two measurements.**
- **The current connection status of a controller.** Only the last reported status is known.
- **Whether a limit is still enforced after `expires_at`.** No event reports this.

## What I would do next

### Scope choices

- **Implemented:** reconciliation, settings, the operator view and the structured output. A correct site state is the
  basis for all other parts.
- **Not implemented:** the optional parts (message broker, database, cloud deployment, authentication), and sending
  commands to controllers.

### Known limitations and improvements

- **Runtime and memory:** `reconcile` processes all records of a site in memory, hence its runtime and memory cost
  scales with the number of records. See [Production use](#production-use) for a live system.
- **Board:** every earlier site state can be replayed, but the board does not update when new records arrive.
- **Command type:** the scenario has one type of command, a maximum power (`target_max_power_kw`). Its states,
  transitions and timeout are configurable for each controller, but another type of command needs a code change.

### Production use

This is not implemented, but I would build it as follows:

| Part | Design |
|---|---|
| Ingestion | three Kafka topics (commands, controller events, telemetry) with the same number of partitions. The key of every record is its `site_id`, so that one consumer receives all records of a site. The consumer stores a record before it commits the offset (at-least-once) |
| Storage | append-only tables in a time series database, such as TimescaleDB |
| Runtime and memory | `reconcile` processes only the active commands of one site and the records of a recent period, such as 24 hours, so the cost does not grow with the history. Older periods are stored as snapshots, and a record that arrives after its period was stored triggers a recomputation of that period. Sites are distributed across consumers by partition |
| When `reconcile` runs | when a new record of the site arrives, and also periodically, because a command can become overdue or the current power stale without a new record |
| Command delivery | redelivery until the controller acknowledges the command, but not after `expires_at` or a replacement. This is safe if the controller handles the `idempotency_key` as assumed. Settings for each controller define whether it respects `effective_at` and `expires_at` |
| Settings (`sites.json`) | a separate repository with reviews and versions, with the version stored in each site state |
| Operator view | an API that returns the latest site state, for a live page |
| Monitoring | metrics for record outcomes and consumer lag, and alerts for discrepancies |

### Tuning from historical data

- **Data:** an offline job runs `reconcile` on the stored records and measures the time from `effective_at` to `applied`
  and the interval between measurements, for each controller and site. The scenario does not contain the delivery
  attempts of a command. In production, they would be stored too, to measure the time from each attempt to `retrieved`
  and `applied`.
- **Settings:** `apply_timeout_seconds` and the retry timeout for command redelivery are set from this distribution, for
  example the 99th percentile. The freshness is set from the interval between measurements, and the tolerance from the
  measurement error of the meter. The output is a reviewed change of `sites.json`.
- **Prediction:** a model can estimate whether a command will be applied in time, from the size of the reduction, the
  lead time (`received_at` to `effective_at`) and the connection status. It is displayed separately, because the site
  state contains only what the records prove.

## How I used AI

- **Use:** Claude Code, for the design discussion, implementation, tests and documentation.
- **Process:** I started with a simple prototype that visualizes the site state. I evolved it over
  several iterations to understand the problem statement and resolve its ambiguities. I made the design decisions along
  the way, reviewed the code, and simplified the code and the documentation by removing redundancy and noise, with
  manual changes where necessary.
- **Rejected or corrected suggestions**
  - **Command order**, derived from `v1` and `v2` in the keys: rejected, because an `idempotency_key` is opaque. Only
    `replaces_idempotency_key` defines a replacement (`test_text_of_the_key_does_not_matter`).
  - **Command states**, hard-coded: replaced with a configuration schema that I designed (`sites.json`). It defines the
    states, transitions and thresholds in a `default` entry, and each site and controller can override them.
  - **Site model**, with one controller for each site: extended to several controllers, where the lowest effective limit
    applies.
  - **Recommendations to the operator**: removed, because the component reports the site state and the operator decides.
- **Verification**
  - **Manual review:** I ran the program throughout development and reviewed the board and the README against the
    supplied records.
  - **Automated checks:** 125 tests, linting (`ruff`) and strict type checking (`mypy`).
  - **Mutation testing:** 24 faults were introduced into the code, one at a time, such as sorting events by
    `received_at` instead of `occurred_at`. The tests detected all of them.
  - **Fuzz testing:** 4,000 scenario files with missing fields, wrong types and extreme dates were processed. This
    revealed an overflow for dates in the year 9999, which is fixed (`test_last_possible_date_is_accepted`).
  - **Clean installation:** the commands in [Setup](#setup) reproduce the output in `examples/`.
