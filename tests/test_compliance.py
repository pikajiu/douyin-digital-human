from controller.compliance import ComplianceGuard


def test_replaces_douyin_prohibited_words():
    guard = ComplianceGuard(enabled=True)
    res = guard.sanitize_output("这款商品全网最低，绝对有效，全网第一，加微信领优惠！")
    assert not res.blocked
    assert "全网最低" not in res.sanitized_text
    assert "绝对有效" not in res.sanitized_text
    assert "全网第一" not in res.sanitized_text
    assert "加微信" not in res.sanitized_text
    assert len(res.replaced_words) >= 4


def test_blocks_offplatform_spam_danmaku():
    guard = ComplianceGuard(enabled=True, user_cooldown_sec=5.0)
    ok, reason = guard.check_incoming_danmaku("u1", "加我微13800138000", now=100.0)
    assert not ok
    assert reason == "blocked_spam_or_offplatform"

    ok2, reason2 = guard.check_incoming_danmaku("u2", "访问 https://spam.example.com", now=100.0)
    assert not ok2
    assert reason2 == "blocked_spam_or_offplatform"


def test_user_cooldown_rate_limiting():
    guard = ComplianceGuard(enabled=True, user_cooldown_sec=10.0)
    ok1, _ = guard.check_incoming_danmaku("alice", "多少钱？", now=10.0)
    ok2, reason2 = guard.check_incoming_danmaku("alice", "再问一次多少钱？", now=15.0)
    ok3, _ = guard.check_incoming_danmaku("alice", "现在呢？", now=21.0)
    assert ok1 is True
    assert ok2 is False and reason2 == "user_cooldown"
    assert ok3 is True


def test_truncates_overlong_speech():
    guard = ComplianceGuard(enabled=True, max_speech_chars=30)
    res = guard.sanitize_output("这是一段非常非常长的直播间话术" * 5)
    assert len(res.sanitized_text) <= 30
    assert res.sanitized_text.endswith("。")
