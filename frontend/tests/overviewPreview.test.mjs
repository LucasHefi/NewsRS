import {test} from 'node:test'
import assert from 'node:assert/strict'
import {isPlaylistPreview,isInitialPlaylistPreview,isWorkflowStatus} from '../src/overviewPreview.ts'
const entry=id=>({id,title:'Skladba',duration_seconds:10,approved:true,file_present:true,source_current:true,lyric_current:true})
const first=entry('00000000-0000-4000-8000-000000000001'),second=entry('00000000-0000-4000-8000-000000000002'),third=entry('00000000-0000-4000-8000-000000000003')
test('preview validates counts, identity, and deleted current item',()=>{
 assert(isInitialPlaylistPreview({total:0,current_found:true,entries:[]}))
 assert(isPlaylistPreview({total:5,current_found:true,entries:[first,second,third]}))
 assert(isPlaylistPreview({total:0,current_found:false,entries:[]}))
 assert(!isInitialPlaylistPreview({total:0,current_found:false,entries:[]}))
 for(const value of [
  {total:0,current_found:true,entries:[first]}, {total:4,current_found:true,entries:[first,second]},
  {total:2,current_found:true,entries:[first,first]}, {total:1,current_found:false,entries:[first]},
  {total:1001,current_found:true,entries:[first,second,third]}, {total:1.5,current_found:true,entries:[first]},
  {total:1,current_found:true,entries:[{...first,id:'not-an-id'}]}, {total:1,current_found:true,entries:[{...first,duration_seconds:NaN}]},
 ]) assert.equal(isPlaylistPreview(value),false,JSON.stringify(value))
})

test('workflow rejects impossible approved text counts',()=>{const value={selected_articles:0,approved_lyrics:1,lyric_documents:1,track_records:0,playlist_entries:0};assert(isWorkflowStatus(value));assert(!isWorkflowStatus({...value,lyric_documents:0}));assert(!isWorkflowStatus({...value,selected_articles:-1}))})
