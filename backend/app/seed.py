"""기본 테스트 데이터 (docs/05_API_SPEC.md '기본 시드 계정').

테스트가 기대는 특수 상품:
- '품절 테스트 상품'   : stock=0  (in_stock 필터, 재고 초과 담기)
- '판매중지 테스트 상품': is_active=False (목록 비노출, 상세 404)
- '100% 오렌지 주스'   : 검색어 % 이스케이프 확인
- '한정 수량 키보드'   : stock=3 (재고 경계값)
"""
from datetime import datetime, timedelta, timezone

from sqlalchemy import text
from sqlalchemy.orm import Session

from .db import Base, SessionLocal, engine
from .models import Product, User
from .security import hash_password

USERS = [
    ("admin@example.com", "Admin1234", "admin"),
    ("user1@example.com", "User1234", "customer"),
    ("user2@example.com", "User1234", "customer"),
]

# (이름, 카테고리, 가격, 재고, 활성)
PRODUCTS = [
    ("무선 이어폰", "가전", 89000, 50, True),
    ("블루투스 스피커", "가전", 59000, 30, True),
    ("한정 수량 키보드", "가전", 129000, 3, True),
    ("USB-C 충전기", "가전", 25000, 100, True),
    ("스마트 워치", "가전", 249000, 15, True),
    ("노이즈캔슬링 헤드폰", "가전", 329000, 8, True),
    ("100% 오렌지 주스", "식품", 4500, 200, True),
    ("유기농 바나나", "식품", 3900, 80, True),
    ("그릭 요거트", "식품", 6800, 60, True),
    ("콜드브루 원액", "식품", 15900, 40, True),
    ("견과류 선물세트", "식품", 32000, 25, True),
    ("수제 그래놀라", "식품", 11000, 35, True),
    ("주방 세제", "생활", 5900, 150, True),
    ("극세사 수건 5매", "생활", 19900, 70, True),
    ("무향 섬유유연제", "생활", 12900, 90, True),
    ("스테인리스 텀블러", "생활", 22000, 45, True),
    ("멀티탭 4구", "생활", 14500, 55, True),
    ("수납 바구니", "생활", 8900, 65, True),
    ("오버핏 후드티", "패션", 49000, 40, True),
    ("데님 팬츠", "패션", 59000, 30, True),
    ("러닝화", "패션", 119000, 20, True),
    ("울 머플러", "패션", 39000, 25, True),
    ("캔버스 백팩", "패션", 69000, 18, True),
    ("면 양말 3족", "패션", 9900, 120, True),
    ("테스트 자동화 입문", "도서", 28000, 30, True),
    ("파이썬 클린코드", "도서", 32000, 22, True),
    ("SQL 첫걸음", "도서", 21000, 40, True),
    ("소프트웨어 테스팅 기초", "도서", 35000, 12, True),
    ("품절 테스트 상품", "생활", 10000, 0, True),
    ("판매중지 테스트 상품", "생활", 10000, 10, False),
]


RESET_LOCK_ID = 7_310_001  # pg_advisory_xact_lock 키 (임의의 고정값)


def reset_and_seed() -> dict:
    """모든 테이블을 지우고 다시 만든 뒤 시드를 넣는다 (QA-01).

    - 동시에 여러 번 호출돼도 안전하도록 advisory lock으로 직렬화한다.
      (Playwright 병렬 워커가 동시에 reset을 부르면 DROP TABLE끼리 충돌해 500이 났다)
    - DROP/CREATE/INSERT를 하나의 트랜잭션으로 묶는다(PostgreSQL은 DDL도 트랜잭션 지원).
      중간에 실패하면 이전 상태 그대로 남는다.
    """
    users = [User(email=e, password_hash=hash_password(p), role=r) for e, p, r in USERS]  # 잠금 밖에서 해시
    base_time = datetime(2026, 1, 1, tzinfo=timezone.utc)
    with engine.begin() as conn:
        conn.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": RESET_LOCK_ID})
        Base.metadata.drop_all(conn)
        Base.metadata.create_all(conn)
        with Session(bind=conn) as db:
            db.add_all(users)
            # 목록 순서대로 1시간씩 늦게 등록된 것으로 만들어 'newest' 정렬 결과를 고정한다.
            db.add_all(
                Product(name=n, category=c, price=pr, stock=s, is_active=a,
                        created_at=base_time + timedelta(hours=i))
                for i, (n, c, pr, s, a) in enumerate(PRODUCTS)
            )
            db.flush()
    return {"users": len(USERS), "products": len(PRODUCTS)}


def seed_if_empty() -> None:
    Base.metadata.create_all(engine)
    # 세션을 먼저 닫아야 한다: 열린 트랜잭션이 users 테이블 잠금을 쥔 채로
    # reset_and_seed()의 DROP TABLE을 기다리면 스스로 교착 상태가 된다.
    with SessionLocal() as db:
        empty = db.query(User).first() is None
    if empty:
        reset_and_seed()
