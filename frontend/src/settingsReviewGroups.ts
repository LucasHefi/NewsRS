export type ReviewGroupName = 'content'|'playback'|'music'|'vst3'|'stream'|'visual'|'system'
export const reviewGroups:Record<ReviewGroupName,readonly string[]> = {
 content:['agent-feed-updates','agent-feed-rules','agent-feed-deletes','agent-feed-conflicts','agent-opml','agent-feed-refresh','agent-article-heading','agent-lyric-heading'],
 playback:['agent-playlist-heading','agent-playlist-entry-heading','agent-local-control','agent-local-start'],
 music:['agent-review-heading','agent-work-link-cleanup','agent-model-removal-title','agent-model-selection','agent-ace-settings','agent-music-start'],
 vst3:['agent-vst3-scan','agent-vst3-render','agent-vst3-preview','agent-vst3-recovery'],
 stream:['agent-obs-video-heading','agent-stream-heading','agent-hls-title','agent-scene-heading','agent-obs-vst-title','agent-obs-scene-create-title','agent-obs-sync-heading'],
 visual:['agent-visual-deletes','agent-visual-title','agent-scene-library'],
 system:['agent-backup-cleanup','agent-session-title','agent-provider-changes-title','agent-dataset-heading','agent-plugin-heading'],
}
