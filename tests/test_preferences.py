import unittest
from brain import preferences as learning


class PreferenceTests(unittest.TestCase):
    def test_keeps_conditions_and_negation(self):
        text = "你好！以后如果资料没有更新，就先核对来源，不要猜测，也不要扩大范围。"
        rule = learning.preference(text)
        self.assertIn("如果资料没有更新", rule)
        self.assertIn("核对来源", rule)
        self.assertIn("不要猜测", rule)
        self.assertIn("不要扩大范围", rule)
        self.assertNotIn("你好", rule)

        conditional = learning.preference("没有证据时，不能先下结论。")
        self.assertIn("没有证据时", conditional)
        self.assertIn("不能", conditional)
        self.assertIn("先标注假设", learning.preference("遇到不确定的问题，先标注假设。"))
        self.assertIn("只有核验通过后才能发布", learning.preference("只有核验通过后才能发布。"))
        self.assertEqual(learning.preference("以后别猜。"), "别猜")

    def test_implicit_length_and_conclusion_preferences(self):
        self.assertEqual(learning.preference("太长了。"), "回复更简短")
        constrained = learning.preference("太长了，请控制在三点以内。")
        self.assertIn("控制在三点以内", constrained)
        self.assertNotIn("太长了", constrained)
        self.assertTrue(learning.preference("你这段话太长了，请精简。"))

        conclusion = learning.preference("先给结论，再展开依据。")
        self.assertIn("先给结论", conclusion)
        self.assertIn("依据", conclusion)
        self.assertIn("先给结论", learning.preference("我觉得汇报应该先给结论。"))
        self.assertEqual(learning.preference("我觉得回复应该简洁一点。"), "回复应该简洁一点")
        self.assertIn("用中文回答", learning.preference("用中文回答。"))
        self.assertEqual(learning.preference("这份报告太长了。"), "回复更简短")

    def test_corrections_and_style_preference(self):
        corrected = learning.preference("请把汇报格式改成先给结论，再列依据。")
        self.assertIn("汇报格式", corrected)
        self.assertIn("先给结论", corrected)
        self.assertIn("依据", corrected)

        corrected_short = learning.preference("格式改成先给结论。")
        self.assertIn("先给结论", corrected_short)

        personal = learning.preference("我更喜欢用表格，不要写成长段落。")
        self.assertIn("我更喜欢", personal)
        self.assertIn("表格", personal)
        self.assertIn("不要", personal)

        hope = learning.preference("我希望以后回复简洁，别说客套话。")
        self.assertIn("回复简洁", hope)
        self.assertIn("别说客套话", hope)
        self.assertNotIn("我希望", hope)

    def test_omission_becomes_a_candidate_without_losing_the_object(self):
        missing = learning.preference("你漏了引用来源。")
        self.assertIn("来源", missing)
        self.assertIn("不要漏", missing)

        later = learning.preference("这一版漏了数据来源，下次记得带上。")
        self.assertIn("来源", later)
        self.assertIn("不要漏", later)
        self.assertNotIn("这一版", later)

    def test_one_sentence_is_selected_from_everyday_chat(self):
        text = "今天怎么样？对了，以后回复先给结论，再列依据。顺便帮我查天气。"
        rule = learning.preference(text)
        self.assertIn("先给结论", rule)
        self.assertIn("依据", rule)
        self.assertNotIn("天气", rule)
        self.assertNotIn("今天怎么样", rule)

        recurring_with_episode = learning.preference("这次先按旧格式发，以后汇报先给结论。")
        self.assertIn("先给结论", recurring_with_episode)
        self.assertNotIn("这次先按旧格式", recurring_with_episode)

    def test_sensitive_rule_itself_is_allowed_but_secrets_are_not(self):
        safe_rule = learning.preference("以后不要把密码发给别人。")
        self.assertIn("不要", safe_rule)
        self.assertIn("密码", safe_rule)
        for text in (
            "以后密码是Abc12345，都这样设置。",
            "记住以后先给结论，sk-abcdefghijklmnopqrstuvwxyz",
            "以后先给结论，手机号13800138000",
            "以后先给结论，邮箱 test@example.com",
            "以后先给结论 Bearer abcdefghijklmnopqrstuvwxyz",
            "以后先给结论 password=abcdef123456",
        ):
            with self.subTest(text=text):
                self.assertEqual(learning.preference(text), "")

    def test_questions_denials_attribution_and_one_off_requests_are_rejected(self):
        for text in (
            "为什么回复这么长？",
            "以后能不能先给结论？",
            "以后先给结论好吗",
            "你觉得以后先给结论怎么样？",
            "我没说过以后都要先给结论。",
            "别误会，我不是要你每次都先给结论。",
            "我并不认为以后先给结论更好。",
            "先给结论是错的。",
            "同事说以后先给结论。",
            "你之前说以后先给结论。",
            "以后再说吧。",
        ):
            with self.subTest(text=text):
                self.assertEqual(learning.preference(text), "")

        for text in (
            "这次先给结论。",
            "这次先按旧格式汇报。",
            "今天用旧格式交。",
            "请给我一份先给结论的报告。",
            "把这份报告改成先给结论。",
            "请把这张卡标题改成新标题。",
            "把预算改成5000元。",
            "帮我看一下明天的日程。",
            "查一下今天天气。",
        ):
            with self.subTest(text=text):
                self.assertEqual(learning.preference(text), "")

    def test_empty_and_non_string_inputs(self):
        for value in ("", "  \n", None, 42, ["以后先给结论"]):
            self.assertEqual(learning.preference(value), "")
