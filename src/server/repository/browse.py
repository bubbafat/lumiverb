"""Browsing a library's clips: the grid's queries. Every repository takes a Session."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone

from sqlalchemy import text
from sqlmodel import Session, select

from src.server import cursors
from src.server.repository import corrections as _corr
from src.server.models.tenant import (
    Asset,
)


class UnifiedBrowseRepository:
    """Cross-library browse — queries active_assets without library_id constraint."""

    SORTABLE_COLUMNS = {
        "asset_id", "taken_at", "created_at", "changed_at", "file_size",
        "iso", "exposure_time_us", "aperture", "focal_length", "rel_path",
    }
    # How a cursor's sort value is read, by the column it's of.
    SORT_VALUES = {
        "asset_id": cursors.text, "rel_path": cursors.text,
        "taken_at": cursors.time, "created_at": cursors.time, "changed_at": cursors.time,
        "file_size": cursors.whole, "iso": cursors.whole, "exposure_time_us": cursors.whole,
        "aperture": cursors.number, "focal_length": cursors.number,
    }

    def __init__(self, session: Session) -> None:
        self._session = session

    def page_ids(
        self,
        *,
        spec: "QuerySpec",
        candidate_ids: list[str] | None = None,
        candidate_scores: dict[str, float] | None = None,
        rating_user_id: str | None = None,
        after: str | None = None,
        limit: int = 500,
    ) -> list[str]:
        """A page's clips' ids, in order: keyset pagination using the QueryFilter algebra.

        If candidate_ids is provided (from the text search), an
        additional ``a.asset_id = ANY(:candidate_ids)`` filter is
        applied. When candidate_scores is also provided, the result is
        ordered by relevance (score DESC) instead of the default
        chronological sort — text search ALWAYS prefers relevance,
        because returning Cards/* mixed with chronologically-newer
        non-Cards results was the core "search is confusing" complaint.
        """
        # Text search forces relevance ordering. Without this override
        # the default sort=taken_at runs and the search's ranking is
        # thrown on the floor.
        relevance_order = candidate_ids is not None and candidate_scores is not None
        sort_col = spec.sort if spec.sort in self.SORTABLE_COLUMNS else "taken_at"
        is_desc = spec.direction.lower() == "desc"
        cmp_op = "<" if is_desc else ">"
        order_dir = "DESC" if is_desc else "ASC"

        conditions: list[str] = []
        params: dict[str, object] = {"limit": limit}

        # --- Candidate set from text search ---
        # When in relevance mode we sort the candidate id list by score
        # descending up here, and feed that ordered list to a SQL
        # `array_position` ORDER BY below. The dict-of-floats only
        # exists to do this sort — once it's done, only the order
        # matters.
        ordered_candidate_ids: list[str] | None = None
        if candidate_ids is not None:
            conditions.append("a.asset_id = ANY(:candidate_ids)")
            params["candidate_ids"] = candidate_ids
            if relevance_order:
                # mypy guard — the relevance_order branch implies non-None
                assert candidate_scores is not None
                ordered_candidate_ids = sorted(
                    candidate_ids,
                    key=lambda aid: (-candidate_scores.get(aid, 0.0), aid),
                )
                params["ordered_candidate_ids"] = ordered_candidate_ids

        # The cursor GET /v1/query gave (its next_cursor): the last clip's
        # sort value, of the sort column's type, and its id. Anything else is
        # a 400 (src/server/cursors.py), never bound as it came.
        cursor_value = cursor_id = None
        if after is not None:
            # In relevance order too its value is the sort column's (it isn't compared there: its place in the list is).
            decoded = cursors.unpacked(after, v=cursors.or_none(self.SORT_VALUES[sort_col]), id=cursors.text)
            cursor_value, cursor_id = decoded["v"], decoded["id"]
            if isinstance(cursor_value, datetime):
                cursor_value = cursor_value.isoformat()  # read as the column's type, as the cursor wrote it

        # --- Cursor in relevance mode: a place in the ranked list ---
        # Results ordered by an ad-hoc score page by position in the
        # ordered candidate list: after the cursor's clip (the last of the
        # page before). Ignoring the cursor here made page 2 repeat page 1.
        if after is not None and relevance_order:
            # A cursor whose clip left the list (it changed between pages)
            # ends the paging rather than starting it over.
            conditions.append(
                "array_position(:ordered_candidate_ids, a.asset_id)"
                " > array_position(:ordered_candidate_ids, CAST(:cursor_id AS text))"
            )
            params["cursor_id"] = cursor_id

        # --- Composite cursor: by (sort column, asset_id) ---
        if after is not None and not relevance_order:
            if sort_col == "asset_id":
                conditions.append(f"a.asset_id {cmp_op} :cursor_id")
                params["cursor_id"] = cursor_id
            else:
                conditions.append(f"""(
                    -- Rows are ordered NULLS LAST: after an undated cursor only
                    -- undated rows follow; after a dated one, later dated rows
                    -- and every undated row.
                    CASE
                        WHEN :cursor_value IS NULL THEN
                            a.{sort_col} IS NULL AND a.asset_id {cmp_op} :cursor_id
                        WHEN a.{sort_col} IS NULL THEN
                            TRUE
                        ELSE
                            (a.{sort_col}, a.asset_id) {cmp_op} (:cursor_value, :cursor_id)
                    END
                )""")
                params["cursor_value"] = cursor_value
                params["cursor_id"] = cursor_id

        # --- Apply structured filters from the QuerySpec tree, and build the query ---
        joins = self._narrow(spec, rating_user_id, conditions, params)
        where_sql = " AND ".join(conditions) if conditions else "TRUE"

        if relevance_order:
            # Sort by the candidate's position in the relevance-ordered
            # array. `array_position` is O(N) per row but the candidate
            # set is bounded (≤MAX_CANDIDATE_IDS=5000) so the constant
            # is small. This replaces the old chronological default
            # which was throwing the search's ranking on the floor.
            order_clause = "array_position(:ordered_candidate_ids, a.asset_id)"
        elif sort_col == "asset_id":
            order_clause = f"a.asset_id {order_dir}"
        else:
            order_clause = f"a.{sort_col} {order_dir} NULLS LAST, a.asset_id {order_dir}"

        id_sql = f"""
            SELECT a.asset_id
            FROM active_assets a
            {joins}
            WHERE {where_sql}
            ORDER BY {order_clause}
            LIMIT :limit
        """
        result = self._session.execute(text(id_sql).bindparams(**params))
        return [row[0] for row in result.all()]

    @staticmethod
    def _narrow(spec: "QuerySpec", rating_user_id: str | None, conditions: list[str], params: dict[str, object]) -> str:
        """The spec's filters, but for its text search, added to a query's conditions and params; the joins they
        read, as SQL. A rating filter is the caller's ratings (rating_user_id)."""
        counter = [0]
        for leaf in spec.structured_filters:
            sql = leaf.to_sql(params, counter)
            if sql and sql != "TRUE":
                conditions.append(sql)
        joins: list[str] = []
        if any(leaf.needs_metadata_join for leaf in spec.structured_filters):
            joins.append(_corr.TAGS_JOIN)  # the tags a person sees
        if spec.needs_location_join:
            from src.server.models.query_filter import LOCATION_JOIN

            joins.append(LOCATION_JOIN)
        if spec.needs_rating_join and rating_user_id:
            params["rating_user_id"] = rating_user_id
            joins.append("LEFT JOIN asset_ratings r ON r.asset_id = a.asset_id AND r.user_id = :rating_user_id")
        return "\n            ".join(joins)

    def days(self, spec: "QuerySpec", rating_user_id: str | None = None) -> list[tuple[date | None, int]]:
        """How many of the spec's clips were taken on each day that has any, the latest first; those with no date
        last (None), as the list has them."""
        conditions: list[str] = []
        params: dict[str, object] = {}
        joins = self._narrow(spec, rating_user_id, conditions, params)
        rows = self._session.execute(text(f"""
            SELECT CAST(a.taken_at AT TIME ZONE 'UTC' AS date) AS day, COUNT(*)
            FROM active_assets a
            {joins}
            WHERE {" AND ".join(conditions) if conditions else "TRUE"}
            GROUP BY day ORDER BY day DESC NULLS LAST
        """), params).all()
        return [(day, count) for day, count in rows]

    def query_page(
        self,
        *,
        spec: "QuerySpec",
        candidate_ids: list[str] | None = None,
        candidate_scores: dict[str, float] | None = None,
        rating_user_id: str | None = None,
        after: str | None = None,
        limit: int = 500,
    ) -> list[Asset]:
        """The clips of page_ids' page, in its order."""
        return self.in_order(self.page_ids(spec=spec, candidate_ids=candidate_ids, candidate_scores=candidate_scores,
                                           rating_user_id=rating_user_id, after=after, limit=limit))

    def in_order(self, asset_ids: list[str]) -> list[Asset]:
        """These clips, in this order (any in the trash left out)."""
        if not asset_ids:
            return []
        stmt = (
            select(Asset)
            .where(Asset.asset_id.in_(asset_ids))
            .where(Asset.deleted_at.is_(None))
        )
        assets_by_id = {a.asset_id: a for a in self._session.exec(stmt).all()}
        return [assets_by_id[aid] for aid in asset_ids if aid in assets_by_id]

    def changed_at_of(self, asset_ids: list[str]) -> dict[str, object]:
        """Each clip's last modified time: the most recent of every time related to it, which the database
        keeps itself (assets.changed_at, tenant migration d9a3f5c1e7b4; not on the ORM model, never sent)."""
        if not asset_ids:
            return {}
        rows = self._session.execute(text("SELECT asset_id, changed_at FROM assets WHERE asset_id = ANY(:ids)"),
                                     {"ids": list(asset_ids)}).all()
        return {asset_id: changed_at for asset_id, changed_at in rows}

    def around(self, day: date, within: int, library_ids: list[str] | None = None) -> list[dict]:
        """What was taken around that day of the year (within days either side) in each earlier year, the latest
        first: the first and last day it was taken, how many clips and videos, and one of them to show, a photo as
        near the day as there is. By when they were taken alone: a file with no date of its own (its last change
        may be when it was copied) isn't in any."""
        mine = "" if library_ids is None else " AND a.library_id = ANY(:library_ids)"
        params: dict[str, object] = {} if library_ids is None else {"library_ids": library_ids}
        oldest, latest = self._session.execute(text(
            f"SELECT MIN(a.taken_at), MAX(a.taken_at) FROM active_assets a WHERE a.taken_at IS NOT NULL{mine}"),
            params).one()
        if oldest is None:
            return []
        # From the year before the oldest to the one after the latest: around New Year, a day is around one of
        # the next year or the last. No further, whatever day is asked for.
        last = min(day.year - 1, latest.year + 1)
        days = {year: _that_day(day, year) for year in range(max(oldest.year - 1, _FIRST_PHOTO), last + 1)}
        params |= {
            "years": list(days),
            "noons": [_utc(d, 12) for d in days.values()],
            "starts": [_utc(d - timedelta(days=within)) for d in days.values()],
            "ends": [_utc(d + timedelta(days=within + 1)) for d in days.values()],
        }
        rows = self._session.execute(text(f"""
            SELECT w.year, MIN(a.taken_at) AS first, MAX(a.taken_at) AS last, COUNT(*) AS count,
                COUNT(*) FILTER (WHERE a.media_type = 'video') AS videos,
                (array_agg(a.asset_id ORDER BY a.media_type = 'video', a.thumbnail_key IS NULL,
                    ABS(EXTRACT(EPOCH FROM a.taken_at - w.noon)), a.asset_id))[1] AS cover_asset_id
            FROM unnest(CAST(:years AS int[]), CAST(:noons AS timestamptz[]), CAST(:starts AS timestamptz[]),
                CAST(:ends AS timestamptz[])) AS w(year, noon, starts, ends)
            JOIN active_assets a ON a.taken_at >= w.starts AND a.taken_at < w.ends{mine}
            GROUP BY w.year ORDER BY w.year DESC
        """), params).mappings().all()
        return [{**row, "date_from": row["first"].astimezone(timezone.utc).date(),
                 "date_to": row["last"].astimezone(timezone.utc).date()} for row in rows]

    def facets(self, spec: "QuerySpec", candidate_ids: list[str] | None = None,
               rating_user_id: str | None = None):
        """Facets' row (routers/facets.py): the filter values among the clips
        the spec finds (its text search's candidates, candidate_ids, already
        found), each kind in one column. A rating filter is the caller's
        ratings (rating_user_id), as the query's: someone else's favorite
        isn't theirs."""
        from src.server.models.query_filter import LOCATION_JOIN, SearchTerm, has_location_sql, location_params

        conditions: list[str] = []
        params: dict[str, object] = {}
        counter = [0]

        if candidate_ids is not None:
            conditions.append("a.asset_id = ANY(:candidate_ids)")
            params["candidate_ids"] = candidate_ids

        # --- Structured filter SQL conditions ---
        joins: list[str] = []
        needs_rating = False
        needs_metadata = False

        for leaf in spec.leaves:
            if isinstance(leaf, SearchTerm):
                continue  # handled via candidate set above
            sql_frag = leaf.to_sql(params, counter)
            conditions.append(sql_frag)
            if leaf.needs_rating_join:
                needs_rating = True
            if leaf.needs_metadata_join:
                needs_metadata = True

        # Build FROM clause with necessary JOINs
        from_clause = "active_assets a"
        joins.append(LOCATION_JOIN)  # the location counts read the effective location
        location_params(params)
        if needs_rating:
            joins.append("LEFT JOIN asset_ratings r ON r.asset_id = a.asset_id AND r.user_id = :rating_user_id")
            params["rating_user_id"] = rating_user_id
        if needs_metadata:
            from src.server.repository.corrections import TAGS_JOIN

            joins.append(TAGS_JOIN)  # the tags a person sees

        where_sql = " AND ".join(conditions) if conditions else "TRUE"
        join_sql = " ".join(joins)

        sql = f"""
            SELECT
                array_agg(DISTINCT a.camera_make) FILTER (WHERE a.camera_make IS NOT NULL) AS camera_makes,
                array_agg(DISTINCT a.camera_model) FILTER (WHERE a.camera_model IS NOT NULL) AS camera_models,
                array_agg(DISTINCT a.lens_model) FILTER (WHERE a.lens_model IS NOT NULL) AS lens_models,
                MIN(a.iso) AS iso_min,
                MAX(a.iso) AS iso_max,
                MIN(a.aperture) AS aperture_min,
                MAX(a.aperture) AS aperture_max,
                MIN(a.focal_length) AS fl_min,
                MAX(a.focal_length) AS fl_max,
                bool_or(a.media_type = 'image') AS has_images,
                bool_or(a.media_type = 'video') AS has_videos,
                COUNT(*) FILTER (WHERE {has_location_sql()}) AS gps_count,
                COUNT(*) FILTER (WHERE loc.status = 'applied' AND loc.source <> 'person') AS guess_count,
                COUNT(*) FILTER (WHERE a.face_count > 0) AS face_count,
                COUNT(*) FILTER (WHERE a.cut_off) AS cut_off_count
            FROM {from_clause}
            {join_sql}
            WHERE {where_sql}
        """

        return self._session.execute(text(sql).bindparams(**params)).one()


_FIRST_PHOTO = 1826  # nothing was taken before; a date that says so is wrong


def _utc(day: date, hour: int = 0) -> datetime:
    return datetime.combine(day, time(hour), timezone.utc)


def _that_day(day: date, year: int) -> date:
    """The same day of another year; 29 February's is the 28th where there's none."""
    try:
        return day.replace(year=year)
    except ValueError:
        return date(year, 2, 28)
