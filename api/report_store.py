"""Versioned daily reports. Preview reads only, and both tables commit together."""
import ast
import hashlib
import json

from fastapi import HTTPException
from google.api_core.exceptions import BadRequest, Conflict
from google.cloud import bigquery


def state_sql(prices, history):
    # One snapshot for both tables. Include timestamps to catch an intervening edit.
    return f"""
      SELECT
        ARRAY(SELECT AS STRUCT p.* FROM `{prices}` p
              WHERE report_date IN UNNEST(@dates) AND market=@market AND state=@state
              ORDER BY ingested_at DESC, TO_JSON_STRING(p)) AS entries,
        ARRAY(SELECT AS STRUCT h.* FROM `{history}` h
              WHERE h.date=@day ORDER BY TO_JSON_STRING(h)) AS past
    """


def snapshot_sql(prices, history):
    return f"SELECT TO_JSON_STRING(s) AS snapshot FROM ({state_sql(prices, history)}) s"


def transaction_sql(prices, history):
    return f"""
    BEGIN TRANSACTION;
    ASSERT (SELECT UPPER(TO_HEX(SHA256(snapshot))) FROM ({snapshot_sql(prices, history)})) = @version
      AS 'report changed since preview';

    DELETE FROM `{prices}`
      WHERE report_date IN UNNEST(@dates) AND market=@market AND state=@state;
    DELETE FROM `{history}` AS h
      WHERE h.date=@day AND EXISTS (
        SELECT 1 FROM UNNEST(JSON_QUERY_ARRAY(@keys)) AS k
        WHERE JSON_VALUE(k,'$[0]')=h.variety AND JSON_VALUE(k,'$[1]')=h.grade
      );

    INSERT INTO `{prices}` (report_date,market,state,arrivals,category,variety,
        min_price,max_price,mid_price,note,market_status,summary_text,ingested_at)
      SELECT CAST(@day AS STRING), @market, @state, JSON_VALUE(p,'$.arrivals'),
        JSON_VALUE(p,'$.category'), JSON_VALUE(p,'$.variety'),
        CAST(JSON_VALUE(p,'$.min_price') AS INT64), CAST(JSON_VALUE(p,'$.max_price') AS INT64),
        CAST(JSON_VALUE(p,'$.mid_price') AS INT64), JSON_VALUE(p,'$.note'),
        JSON_VALUE(p,'$.market_status'), JSON_VALUE(p,'$.summary_text'), CURRENT_TIMESTAMP()
      FROM UNNEST(JSON_QUERY_ARRAY(@prices)) AS p;
    INSERT INTO `{history}` (date,variety,grade,min_price,max_price)
      SELECT @day, JSON_VALUE(p,'$.variety'), JSON_VALUE(p,'$.grade'),
        CAST(JSON_VALUE(p,'$.min_price') AS INT64), CAST(JSON_VALUE(p,'$.max_price') AS INT64)
      FROM UNNEST(JSON_QUERY_ARRAY(@history)) AS p;
    COMMIT TRANSACTION;
    """


def signature(rows):
    # Ignore display ordering, generated midpoints and ingestion time.
    prices = []
    comments = []
    for row in rows:
        if row["category"] == "COMMENTARY":
            continue
        if row["category"] == "SUMMARY":
            comments.extend((row["summary_text"] or "").splitlines())
        else:
            prices.append(tuple(row.get(k) or "" for k in
                                ("category", "variety", "min_price", "max_price", "note")))
    head = rows[0]
    arrivals = ast.literal_eval(head.get("arrivals") or "{}")
    return sorted(prices), sorted(comments), arrivals, head.get("market_status") or ""


def price_count(rows):
    return sum(bool(p.get("variety")) for p in rows)


def classify(entries, past, prices, keys):
    latest = [r for r in entries if r["ingested_at"] == entries[0]["ingested_at"]]
    if latest and signature(latest) == signature(prices):
        return "duplicate", price_count(latest)
    overlaps = sum((r["variety"], r["grade"]) in keys for r in past)
    if latest or overlaps:
        return "replace", price_count(latest) or overlaps
    return "publish", 0


def unique_history(rows):
    result = {}
    for row in rows:
        key = (row["variety"], row["grade"])
        if key in result and row != result[key]:
            raise HTTPException(422, f"Conflicting prices for {key[0]} {key[1]}. Check the grade.")
        result[key] = row
    return list(result.values())


def save(client, tables, day, prices, history, previous_keys, *, preview=False, expected=None):
    if not price_count(prices) or not history:
        raise HTTPException(422, "A report needs at least one priced variety.")
    history = unique_history(history)
    first = prices[0]
    scalar = bigquery.ScalarQueryParameter
    params = [
        scalar("day", "DATE", day),
        bigquery.ArrayQueryParameter("dates", "STRING",
            [day.isoformat(), day.strftime("%d.%m.%Y"), day.strftime("%d-%m-%Y")]),
        scalar("market", "STRING", first["market"]), scalar("state", "STRING", first["state"]),
    ]
    job = client.query(snapshot_sql(*tables), job_config=bigquery.QueryJobConfig(query_parameters=params))
    snapshot = next(iter(job.result()))["snapshot"]
    version = hashlib.sha256(snapshot.encode()).hexdigest().upper()
    state = json.loads(snapshot)
    keys = {(r["variety"], r["grade"]) for r in history}
    action, count = classify(state["entries"], state["past"], prices, keys)
    info = dict(action=action, version=version, previous_count=count, new_count=price_count(prices))
    if preview:
        return info
    if action == "duplicate":
        return dict(info, chilli_prices_count=0, historical_count=0)
    if expected != version and (action == "replace" or expected is not None):
        raise HTTPException(409, detail=info)
    # Only remove history attributable to this report or keys being replaced.
    keys.update(previous_keys(state["entries"], state["past"]))
    params += [scalar("version", "STRING", version),
               scalar("prices", "STRING", json.dumps(prices)),
               scalar("history", "STRING", json.dumps(history)),
               scalar("keys", "STRING", json.dumps(sorted(keys)))]
    # Concurrent first publishes can both see an empty day. Use the same job ID
    # for that snapshot so only one transaction can start, even for different drafts.
    slot = hashlib.sha256(str((tables, day, version)).encode()).hexdigest()
    config = bigquery.QueryJobConfig(query_parameters=params)
    for attempt in range(4):
        job_id = f"market_{slot}_{attempt}"
        try:
            client.query(transaction_sql(*tables), job_config=config, job_id=job_id,
                         job_retry=None).result()
            break
        except Conflict:
            prior = client.get_job(job_id, location=job.location)
            if prior.error_result and attempt < 3:
                continue
            raise HTTPException(409, "Another publish is in progress or completed. Refresh the report.") from None
        except BadRequest as exc:
            if "report changed since preview" in str(exc):
                raise HTTPException(409, "The report changed. Review a fresh preview.") from None
            raise
    return dict(info, chilli_prices_count=len(prices), historical_count=len(history))
