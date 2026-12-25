from unittest.mock import patch
from datetime import date

from django.test import TestCase
from django.core.cache import cache
from rest_framework.exceptions import ValidationError
from rest_framework.test import APIRequestFactory, force_authenticate

from app.accounts.models import User
from app.accounts.views import UserAccountView, UserConversationStatisticsView


class DailyStatisticsTests(TestCase):
    def setUp(self):
        cache.clear()
        self.factory = APIRequestFactory()
        self.admin = User.objects.create_superuser(username="daily-admin", password="test-password")
        self.users = [User.objects.create_user(username=f"daily-{i:02}", password="test-password") for i in range(12)]

    def gateway(self, method, path, json=None):
        if path == "/api/get-user-use-count":
            return {}
        names = json.get("user_name_list", [])
        return {name: {"conversation_count": int(name[-2:]) if name[-2:].isdigit() else 0,
                       "message_count": int(name[-2:]) * 2 if name[-2:].isdigit() else 0,
                       "model_message_counts": {"test-model": int(name[-2:])} if name[-2:].isdigit() else {}}
                for name in names}

    def request_list(self, **query):
        request = self.factory.get("/0x/user/", query)
        force_authenticate(request, self.admin)
        return UserAccountView.as_view()(request)

    @patch("app.accounts.views.req_gateway")
    def test_daily_sort_is_global_before_pagination_and_uses_shanghai_midnight(self, gateway):
        gateway.side_effect = self.gateway
        response = self.request_list(q="daily-", ordering="-message_count", page_size=3,
                                     statistics_period="day", statistics_date="2026-12-08")
        self.assertEqual(response.status_code, 200)
        self.assertEqual([row["username"] for row in response.data["results"]], ["daily-11", "daily-10", "daily-09"])
        stats = next(call.kwargs["json"] for call in gateway.call_args_list if call.args[1] == "/api/conversation-statistics")
        self.assertEqual(stats["day_start"], 1796659200)
        self.assertEqual(len(stats["user_name_list"]), 13)
        self.assertEqual(response.data["statistics_timezone"], "Asia/Shanghai")
        response = self.request_list(q="daily-", ordering="message_count", page_size=3, page=2)
        self.assertEqual([row["username"] for row in response.data["results"]], ["daily-02", "daily-03", "daily-04"])

    @patch("app.accounts.views.req_gateway")
    def test_default_keeps_cumulative_and_all_visible_columns_sort(self, gateway):
        gateway.side_effect = self.gateway
        response = self.request_list()
        self.assertEqual(response.data["statistics_period"], "total")
        for call in gateway.call_args_list:
            self.assertNotIn("day_start", call.kwargs["json"])
        for field in ("id", "username", "is_active", "allow_multiple_sessions", "model_limit",
                      "force_chat_mode", "expired_date", "conversation_count", "message_count", "model_message_counts", "remark"):
            for sign in ("", "-"):
                self.assertEqual(self.request_list(ordering=sign + field).status_code, 200, sign + field)

    def test_invalid_period_date_and_ordering_are_rejected_before_gateway_access(self):
        for query in ({"statistics_period": "month"}, {"statistics_period": "day", "statistics_date": "2026-02-30"},
                      {"statistics_period": "day", "statistics_date": "20261208"}, {"ordering": "password"}):
            with patch("app.accounts.views.req_gateway") as gateway:
                self.assertEqual(self.request_list(**query).status_code, 400)
                gateway.assert_not_called()

    @patch("app.accounts.views.req_gateway")
    def test_daily_details_keep_title_privacy_and_do_not_change_quotas(self, gateway):
        user = self.users[0]
        gateway.return_value = {"conversation_count": 1, "message_count": 2, "model_message_counts": {"test": 2},
                                "conversations": [{"conversation_id": "conversation-id", "title": "private title", "message_count": 2}]}
        before = (user.daily_quota, user.monthly_quota)
        request = self.factory.get(f"/0x/user/conversation-statistics/{user.pk}", {
            "statistics_period": "day", "statistics_date": "2026-12-08"})
        force_authenticate(request, self.admin)
        response = UserConversationStatisticsView.as_view()(request, user_id=user.pk)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["conversations"][0]["display_title"], "conversation-id")
        self.assertNotIn("title", response.data["conversations"][0])
        self.assertIn("day_start", gateway.call_args.kwargs["json"])
        user.refresh_from_db()
        self.assertEqual((user.daily_quota, user.monthly_quota), before)
        force_authenticate(request, user)
        self.assertEqual(UserConversationStatisticsView.as_view()(request, user_id=user.pk).status_code, 403)

    @patch("app.accounts.views.req_gateway")
    def test_daily_message_switch_sorts_all_users_before_pagination_and_preserves_other_totals(self, gateway):
        def stats(method, path, json=None):
            if path == '/api/get-user-use-count':
                return {}
            return {name: {'message_count': (11-int(name[-2:]) if 'day_start' in json else int(name[-2:])*10+7),
                           'conversation_count': int(name[-2:])+50, 'model_message_counts': {'model': int(name[-2:])+100}}
                    for name in json['user_name_list'] if name[-2:].isdigit()}
        gateway.side_effect = stats
        response = self.request_list(q='daily-', ordering='-message_count', page_size=3,
                                     statistics_period='total', message_count_period='day')
        self.assertEqual(response.status_code, 200)
        self.assertEqual([row['username'] for row in response.data['results']], ['daily-00','daily-01','daily-02'])
        row = response.data['results'][0]
        self.assertEqual((row['message_count'], row['conversation_count'], row['model_message_counts']), (11,50,{'model':100}))
        self.assertEqual(response.data['statistics_period'], 'total')
        self.assertEqual(response.data['message_count_period'], 'day')
        calls = [call.kwargs['json'] for call in gateway.call_args_list if call.args[1] == '/api/conversation-statistics']
        self.assertEqual(len(calls),2)
        self.assertEqual(len(calls[0]['user_name_list']),13)
        self.assertIn('day_start',calls[0])
        self.assertNotIn('day_start',calls[1])

    @patch("app.accounts.views.req_gateway")
    def test_selected_historical_day_takes_precedence_without_a_second_statistics_query(self, gateway):
        gateway.side_effect = self.gateway
        response = self.request_list(statistics_period='day',statistics_date='2026-12-08',message_count_period='total')
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.data['message_count_date'],'2026-12-08')
        self.assertEqual(response.data['message_count_period'],'day')
        calls = [call.kwargs['json'] for call in gateway.call_args_list if call.args[1] == '/api/conversation-statistics']
        self.assertEqual(len(calls),1)
        self.assertEqual(calls[0]['day_start'],1796659200)

    @patch("app.accounts.views.req_gateway")
    def test_daily_switch_advances_at_midnight_without_modifying_user_limits(self, gateway):
        gateway.side_effect = self.gateway
        for day in [date(2026,12,16),date(2026,12,17)]:
            with patch('app.accounts.statistics.timezone.localdate',return_value=day):
                response=self.request_list(message_count_period='day')
            self.assertEqual(response.data['message_count_date'],day.isoformat())
        calls=[call.kwargs['json'] for call in gateway.call_args_list if call.args[1]=='/api/conversation-statistics' and 'day_start' in call.kwargs['json']]
        self.assertEqual(calls[1]['day_start']-calls[0]['day_start'],86400)
        for user in self.users:
            user.refresh_from_db()
            self.assertEqual((user.daily_quota,user.monthly_quota,user.unified_model_limits),(0,0,{}))

    def test_invalid_message_period_is_rejected_before_gateway_access(self):
        with patch('app.accounts.views.req_gateway') as gateway:
            self.assertEqual(self.request_list(message_count_period='invalid').status_code,400)
            gateway.assert_not_called()

    @patch('app.accounts.views.req_gateway')
    def test_statistics_sort_failure_still_returns_users_and_an_unavailable_indicator(self, gateway):
        gateway.side_effect = lambda method,path,json=None: {} if path=='/api/get-user-use-count' else (_ for _ in ()).throw(ValidationError('test outage'))
        response=self.request_list(ordering='-message_count',page_size=3,message_count_period='day')
        self.assertEqual(response.status_code,200)
        self.assertFalse(response.data['statistics_available'])
        self.assertEqual([row['username'] for row in response.data['results']],['daily-11','daily-10','daily-09'])

    @patch('app.accounts.views.req_gateway')
    def test_malformed_statistics_cannot_break_sorting(self, gateway):
        for invalid in [[], {'daily-00':None}, {'daily-00':{'message_count':'bad'}}, {'daily-00':{'model_message_counts':[]}}]:
            gateway.side_effect=lambda method,path,json=None: {} if path=='/api/get-user-use-count' else invalid
            response=self.request_list(ordering='message_count')
            self.assertEqual(response.status_code,200)
            self.assertFalse(response.data['statistics_available'])

    @patch('app.accounts.views.req_gateway')
    def test_expiry_sorting_keeps_permanent_users_last_in_both_directions(self, gateway):
        gateway.side_effect=self.gateway
        for user,expiry in zip(self.users[:2],[date(2027,1,1),date(2026,12,31)]):
            user.expired_date=expiry
            user.save(update_fields=['expired_date'])
        for ordering,names in [('expired_date',['daily-01','daily-00']),('-expired_date',['daily-00','daily-01'])]:
            response=self.request_list(ordering=ordering,page_size=3)
            self.assertEqual([row['username'] for row in response.data['results'][:2]],names)
            self.assertIsNone(response.data['results'][2]['expired_date'])

    @patch('app.accounts.views.req_gateway')
    def test_sorting_and_daily_display_are_read_only_with_nonzero_usage_policies(self, gateway):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext
        user = self.users[0]
        user.daily_quota, user.monthly_quota = 7, 23
        user.unified_model_limits = {
            'overall': {'hour_limit': 5, 'day_limit': 11, 'week_limit': 19},
            'models': [{'id': 'gpt-a', 'hour_limit': 2, 'week_limit': 4}],
        }
        user.model_policies = [{'account_id': 99, 'models': [{'id': 'legacy', 'hour_limit': 3}]}]
        user.save(update_fields=['daily_quota', 'monthly_quota', 'unified_model_limits', 'model_policies'])
        before = (user.daily_quota, user.monthly_quota, user.unified_model_limits,
                  user.model_policies, user.authorization_version)
        gateway.side_effect = self.gateway
        with CaptureQueriesContext(connection) as queries:
            for period in ['total', 'day']:
                for field in ['expired_date', 'conversation_count', 'message_count']:
                    for sign in ['', '-']:
                        response = self.request_list(ordering=sign+field, message_count_period=period)
                        self.assertEqual(response.status_code, 200)
            cumulative = self.request_list()
        writes = [query['sql'] for query in queries if query['sql'].lstrip().split(None,1)[0].upper()
                  in {'INSERT', 'UPDATE', 'DELETE', 'REPLACE'}]
        self.assertEqual(writes, [])
        user.refresh_from_db()
        self.assertEqual((user.daily_quota, user.monthly_quota, user.unified_model_limits,
                          user.model_policies, user.authorization_version), before)
        self.assertEqual(cumulative.data['statistics_period'], 'total')
        self.assertEqual(cumulative.data['message_count_period'], 'total')
