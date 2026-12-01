import ast
import asyncio
import math
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace as NS


class SiteAdminTests(unittest.TestCase):
    def setUp(self):
        self.clock = 1800000000.0
        self.saved = 0
        source = Path(__file__).resolve().parents[1] / 'trial_subscription.py'
        tree = ast.parse(source.read_text(encoding='utf-8'))
        original = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == 'SiteBridge')
        names = {'server_voice_snapshot', 'server_voice_change', 'checkpoint_voice', 'disconnected', 'initialize_voice', 'admin_state', 'execute_command', 'snapshot', 'voice_snapshot', 'sponsor_guild', 'members_intent', 'member_cache'}
        methods = [node for node in original.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in names]
        klass = ast.ClassDef(name='Bridge', bases=[], keywords=[], body=methods, decorator_list=[])
        validator = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == 'valid_promotion_text')
        project_names = {'PROJECT_GUILD_ID', 'PROJECT_ACCESS_USER_ID'}
        project_ids = [node for node in tree.body if isinstance(node, ast.Assign)
                       and any(isinstance(target, ast.Name) and target.id in project_names for target in node.targets)]
        project_access = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == 'has_project_access')
        module = ast.fix_missing_locations(ast.Module(body=[*project_ids, project_access, validator, klass], type_ignores=[]))
        self.scope = {'time': NS(time=lambda: self.clock, monotonic=lambda: self.clock), 'math': math, 'asyncio': asyncio, 're': __import__('re'), 'SiteUnavailable': RuntimeError,
                      'discord': NS(VoiceChannel=type('VoiceChannel', (), {}), StageChannel=type('StageChannel', (), {}), TextChannel=type('TextChannel', (), {}), HTTPException=RuntimeError)}
        exec(compile(module, str(source), 'exec'), self.scope)
        self.bridge = self.scope['Bridge']()
        self.bridge.data = {'voice': {}, 'server_voice': {}, 'voice_tracking_since': self.clock, 'snapshots': {}, 'applications': {}}
        self.bridge.voice_initialized = True
        self.bridge.seen = {}
        self.bridge.status_retry = {}
        self.bridge.changed = NS(set=lambda: None)
        self.bridge.save = lambda: None

    def test_voice_counts_active_time_but_never_the_disconnected_gap(self):
        bridge = self.bridge
        member = NS(id=123456789012345678, voice=NS(channel=NS(name='Комната')))
        bridge.server_voice_change(member.id, True)
        self.clock += 60
        self.assertEqual(bridge.server_voice_snapshot(member)['totalSeconds'], 60)
        bridge.checkpoint_voice()
        self.clock += 600
        asyncio.run(bridge.disconnected())
        self.assertEqual(bridge.server_voice_snapshot(member)['totalSeconds'], 60)
        bridge.server_voice_change(member.id, True)
        self.clock += 15
        self.assertEqual(bridge.server_voice_snapshot(member)['totalSeconds'], 75)
        bridge.server_voice_change(member.id, False)
        self.assertEqual(bridge.data['server_voice'][str(member.id)]['total'], 75)

    def test_roster_excludes_bots_and_exports_real_avatar_roles_and_unknown_sponsor(self):
        class Asset:
            def with_size(self, size):
                self.size = size
                return self

            def with_static_format(self, value):
                return self

            def __str__(self):
                return 'https://cdn.discordapp.com/avatars/123456789012345678/' + 'a' * 32 + '.webp?size=64'

        member = NS(id=123456789012345678, bot=False, display_name='Member', name='discord.member', global_name='Member', nick='Nick', display_avatar=Asset(),
                    roles=[], voice=None, joined_at=datetime(2026, 1, 1, tzinfo=timezone.utc))
        bot_member = NS(id=223456789012345678, bot=True)
        role = NS(id=323456789012345678, name='Access', color='#abcdef', managed=False, permissions=NS(), is_assignable=lambda: True)
        guild = NS(id=423456789012345678, name='Guild', chunked=True, members=[member, bot_member], roles=[role], channels=[],
                   get_member=lambda uid: member if uid == member.id else bot_member)
        config = {'role_id': role.id, 'required_guild_id': 523456789012345678, 'invite': 'https://discord.gg/sponsor', 'members': {}, 'blocks': {}, 'applications': {}}
        bridge = self.bridge
        bridge.guild_id = guild.id
        bridge.approval_channel = 1567326285917716531
        bridge.bot = NS(is_ready=lambda: False)
        bridge.fleet = NS(entries=[], settings=NS(guild=lambda uid: {}))
        bridge.service = NS(config=lambda uid: config, promotion_text=lambda uid: 'Готовое сообщение')
        captured = []

        async def target():
            return guild, member.id, None

        async def request(*args):
            captured.append(args[2])

        bridge.approval_target = target
        bridge.request = request
        asyncio.run(bridge.admin_state())
        body = captured[0]
        self.assertEqual(body['bridgeVersion'], 3)
        self.assertEqual(body['accessPolicy']['promotionText'], 'Готовое сообщение')
        self.assertEqual(len(body['users']), 1)
        self.assertEqual(body['users'][0]['username'], 'discord.member')
        self.assertIn('/avatars/123456789012345678/', body['users'][0]['avatar'])
        self.assertIsNone(body['users'][0]['sponsor']['member'])
        self.assertEqual(body['users'][0]['voice']['inVoice'], False)
        self.assertEqual(body['roles'][0]['name'], 'Access')

    def test_access_message_validates_and_persists_the_exact_text(self):
        bridge = self.bridge
        config = {}
        bridge.actions = {'access.message.set'}
        bridge.service = NS(config=lambda uid: config, save=lambda: setattr(self, 'saved', self.saved + 1))

        async def validate(task):
            return NS(id=123456789012345678), NS(id=223456789012345678)

        bridge.validate_command = validate
        message = '🎁 Скопируйте текст\nhttps://discord.gg/project'
        for invalid in ('   ', 'x' * 1017, '🎁' * 509, '```пример```'):
            with self.assertRaises(RuntimeError):
                asyncio.run(bridge.execute_command({'action': 'access.message.set', 'payload': {'promotionText': invalid}}))
        self.assertEqual(config, {})
        asyncio.run(bridge.execute_command({'action': 'access.message.set', 'payload': {'promotionText': message}}))
        self.assertEqual(config['promotion_text'], message)
        self.assertEqual(self.saved, 1)

    def test_policy_changes_validate_every_field_before_writing(self):
        bridge = self.bridge
        config = {'role_id': 123456789012345678, 'required_guild_id': 523456789012345678}
        settings = {}
        guild = NS(id=423456789012345678, get_channel=lambda uid: None)
        role = NS(id=323456789012345678, permissions=NS(administrator=True))
        bridge.actions = {'guild.settings'}
        bridge.fleet = NS(entries=[], settings=NS(guild=lambda uid: settings))
        bridge.service = NS(config=lambda uid: config, role=lambda guild, uid: role)

        async def validate(task):
            return guild, NS(id=123456789012345678)

        bridge.validate_command = validate
        task = {'action': 'guild.settings', 'payload': {'errorChannelId': None, 'accessRoleId': str(role.id)}}
        with self.assertRaisesRegex(RuntimeError, 'административную роль'):
            asyncio.run(bridge.execute_command(task))
        self.assertEqual(config['role_id'], 123456789012345678)
        self.assertEqual(settings, {})
        role.permissions.administrator = False
        task['payload']['sponsorGuildId'] = '623456789012345678'
        with self.assertRaisesRegex(RuntimeError, 'не подключён'):
            asyncio.run(bridge.execute_command(task))
        self.assertEqual(settings, {})
        task['payload']['sponsorGuildId'] = str(config['required_guild_id'])
        task['payload']['sponsorInvite'] = 'javascript:alert(1)'
        with self.assertRaisesRegex(RuntimeError, 'приглашение'):
            asyncio.run(bridge.execute_command(task))
        self.assertEqual(settings, {})
        task['payload']['sponsorInvite'] = 'https://discord.gg/sponsor'
        asyncio.run(bridge.execute_command(task))
        self.assertEqual(config['role_id'], role.id)
        self.assertEqual(config['invite'], 'https://discord.gg/sponsor')
        self.assertIsNone(settings['error_channel_id'])

    def test_changing_the_default_role_keeps_existing_access_on_its_recorded_role(self):
        bridge = self.bridge
        uid = 123456789012345678
        old_role, new_role = 323456789012345678, 323456789012345679
        member = NS(roles=[NS(id=old_role)])
        guild, sponsor = NS(id=423456789012345678), NS(id=523456789012345678)
        config = {'role_id': new_role, 'required_guild_id': sponsor.id, 'members': {str(uid): {'role_id': old_role, 'state': 'active'}},
                  'blocks': {}, 'applications': {}, 'revocations': {}, 'project_invite': 'https://discord.gg/project',
                  'invite': 'https://discord.gg/sponsor', 'forgotten_invite': 'https://discord.gg/target'}
        candidate = NS(is_ready=lambda: True, get_guild=lambda gid: sponsor if gid == sponsor.id else guild)
        bridge.guild_id = guild.id
        bridge.bot = candidate
        bridge.fleet = NS(entries=[(candidate, None)])
        bridge.service = NS(config=lambda gid: config, promotion_text=lambda gid: 'Test')

        async def membership(selected, user_id):
            return True, member

        bridge.membership = membership
        result = asyncio.run(bridge.snapshot(uid))
        self.assertEqual(result['status'], 'active')


if __name__ == '__main__':
    unittest.main()
