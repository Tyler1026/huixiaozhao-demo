import copy
import io
import json
import unittest
from unittest.mock import Mock

from backend.access_control import PROJECT_MAP_FIELDS
from backend.project_deletion import apply_project_tombs
from backend.sync_route import SyncDependencies, handle_sync


class ProjectDeletionTests(unittest.TestCase):
    def test_project_owned_records_are_removed_without_touching_parent_or_other_city(self):
        state = {field: {'qa': {'value': 'test'}, 'root': {'value': 'original'},
                         'other': {'value': 'other city'}} for field in PROJECT_MAP_FIELDS | {'KB_CHAT'}}
        state.update(DEMANDS=[{'id':'qa'}, {'id':'receipt','projKey':'qa'},
                              {'id':'original','projKey':'root'}, {'id':'other'}],
                     UPLOAD_TOMBS={'qa::test.txt':1, 'root::original.txt':2},
                     KB_CHAT_TOMBS={'qa::session':1, 'other::session':2},
                     REPORT_REQUESTS=[{'id':'original-city-report','projectKey':'root'}])
        original = copy.deepcopy(state)
        apply_project_tombs(state, {'qa'})
        for field in PROJECT_MAP_FIELDS | {'KB_CHAT'}:
            self.assertNotIn('qa',state[field])
            self.assertEqual(state[field]['root'],original[field]['root'])
            self.assertEqual(state[field]['other'],original[field]['other'])
        self.assertEqual(state['DEMANDS'],original['DEMANDS'][2:])
        self.assertEqual(state['UPLOAD_TOMBS'],{'root::original.txt':2})
        self.assertEqual(state['KB_CHAT_TOMBS'],{'other::session':2})
        self.assertEqual(state['REPORT_REQUESTS'],original['REPORT_REQUESTS'])

    def test_stale_snapshot_cannot_restore_deleted_demand_or_followup_records(self):
        state = {'PROJECTS':{'qa':{'city':'湖州市','isDemand':True},'root':{'city':'湖州市'}},
                 'DOCK_LOGS':{'qa':[{'id':'qa-log'}],'root':[{'id':'original-log'}]},
                 'DEMANDS':[{'id':'qa','projKey':'qa'},{'id':'root','projKey':'root'}]}
        stale = copy.deepcopy(state)
        for incoming in ({'PROJECTS':{'root':state['PROJECTS']['root']},'DELETED_PROJECTS':['qa']},stale):
            writes=[]
            deps=SyncDependencies(True,lambda:json.dumps(state),lambda value:writes.append(value) or True,
                                  'unused',lambda:None,lambda value:value)
            responder=Mock();responder.wfile=io.BytesIO()
            handle_sync(responder,json.dumps(incoming).encode(),deps)
            self.assertTrue(json.loads(responder.wfile.getvalue())['ok'])
            state=json.loads(writes[-1])
            self.assertNotIn('qa',state['PROJECTS'])
            self.assertNotIn('qa',state['DOCK_LOGS'])
            self.assertEqual(state['DEMANDS'],[{'id':'root','projKey':'root'}])
            self.assertEqual(state['DOCK_LOGS']['root'],[{'id':'original-log'}])


if __name__=='__main__':
    unittest.main()
