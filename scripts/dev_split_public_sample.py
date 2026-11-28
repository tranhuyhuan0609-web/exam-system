"""DEV (DB local): tách kho câu hỏi system-public thành 2 tầng.

* Tầng 1 — mẫu công khai (SEO): tối đa `--per-skill` câu mỗi "dạng" (taxonomy SKILL) giữ `access_tier = FREE`,
  nên vẫn hiện ở `/questions/published` và `/cau-hoi` kèm đáp án.
* Tầng 2 — kho luyện tập: các câu còn lại chuyển `access_tier = STUDENT_PRO`; chúng biến mất khỏi danh sách công
  khai nhưng vẫn được bốc vào đề luyện do máy chủ chấm (`practice-blueprints`, có giới hạn đề/ngày).

    python scripts/dev_split_public_sample.py                      # chạy thử: chỉ in số liệu
    python scripts/dev_split_public_sample.py --apply              # ghi
    python scripts/dev_split_public_sample.py --apply --undo       # đưa mọi câu của prefix về FREE

Câu mẫu của mỗi dạng được chọn tất định: ưu tiên mỗi dạng câu một câu (Phần I, II, III), mức độ dễ trước.
"""

from __future__ import annotations

import argparse
import asyncio
import socket
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

# Windows asyncio + asyncpg may pick IPv6 ::1 for "localhost" while Postgres binds 127.0.0.1.
_orig_getaddrinfo = socket.getaddrinfo
socket.getaddrinfo = (
    lambda h, p, f=0, t=0, pr=0, fl=0: _orig_getaddrinfo(
        "127.0.0.1" if h == "localhost" else h, p, socket.AF_INET if h == "localhost" else f, t, pr, fl
    )
)

from sqlalchemy import text  # noqa: E402

from app.platform.models import SYSTEM_PUBLIC_TENANT_ID  # noqa: E402
from app.platform.tenancy import DbRole, tenant_transaction  # noqa: E402

_RANKED = """
WITH typed AS (
    SELECT q.id, q.access_tier, q.primary_taxonomy_node_id AS skill, q.item_type,
           row_number() OVER (PARTITION BY q.primary_taxonomy_node_id, q.item_type
                              ORDER BY CASE q.difficulty_level WHEN 'NB' THEN 0 WHEN 'TH' THEN 1
                                            WHEN 'VD' THEN 2 ELSE 3 END, q.id) AS round_no
    FROM questions q
    WHERE q.tenant_id = :system
      AND q.stable_code LIKE :prefix
      AND q.publication_status = 'PUBLISHED'
),
ranked AS (
    -- one of each item type first (round 1), then the next round
    SELECT t.id, t.access_tier,
           row_number() OVER (PARTITION BY t.skill
                              ORDER BY t.round_no,
                                       CASE t.item_type WHEN 'SINGLE_CHOICE' THEN 0 WHEN 'CLUSTER_TRUE_FALSE' THEN 1
                                                        WHEN 'SHORT_NUMERIC' THEN 2 ELSE 3 END) AS rn
    FROM typed t
)
"""


async def run(*, prefix: str, per_skill: int, apply: bool, undo: bool) -> None:
    like = prefix + "%"
    async with tenant_transaction(SYSTEM_PUBLIC_TENANT_ID, role=DbRole.APP_RW) as session:
        params = {"system": SYSTEM_PUBLIC_TENANT_ID, "prefix": like, "k": per_skill}
        target = "'FREE'" if undo else "CASE WHEN r.rn <= :k THEN 'FREE' ELSE 'STUDENT_PRO' END"
        stats = (
            await session.execute(
                text(
                    _RANKED
                    + f"SELECT {target} AS tier, count(*) AS n, count(*) FILTER (WHERE r.access_tier <> {target}) "
                    "AS changes FROM ranked r GROUP BY 1 ORDER BY 1"
                ),
                params,
            )
        ).all()
        for row in stats:
            print(f"{row.tier:12} {row.n:6} câu  (thay đổi: {row.changes})")
        if not apply:
            print("chạy thử — không ghi gì. Thêm --apply để ghi.")
            await session.rollback()
            return
        moved = await session.execute(
            text(
                _RANKED + f"UPDATE questions q SET access_tier = {target} FROM ranked r "
                f"WHERE q.id = r.id AND q.access_tier <> {target}"
            ),
            params,
        )
        print(f"đã cập nhật {moved.rowcount} câu.")


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--prefix", default="SYS-GDRIVE-", help="stable_code prefix in the system tenant")
    p.add_argument("--per-skill", type=int, default=3, help="câu mẫu công khai (FREE) giữ lại mỗi dạng")
    p.add_argument("--apply", action="store_true", help="ghi vào DB (mặc định: chạy thử)")
    p.add_argument("--undo", action="store_true", help="đưa mọi câu của prefix về FREE")
    a = p.parse_args()
    asyncio.run(run(prefix=a.prefix, per_skill=max(0, a.per_skill), apply=a.apply, undo=a.undo))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
