import type { ReviewV3Data } from '../../../api';
import { formatTime } from '../../../lib/format';
import { eventLabels, resolutionLabels } from '../labels/v3Labels';
import { text } from './shared';

export function HistoryTab({ data }: { data: ReviewV3Data }) {
  const ruleMap = new Map(data.rules.map((rule) => [rule.id, rule.rule_id]));
  const events = [...data.events].sort(
    (a, b) => new Date(a.created_at).getTime() - new Date(b.created_at).getTime() || a.id - b.id,
  );
  return (
    <div>
      <h3>Riwayat event review</h3>
      {!events.length ? (
        <p className="empty">Belum ada event review.</p>
      ) : (
        <ol className="v3-timeline">
          {events.map((event) => {
            const after = event.after_state ?? {};
            const changes = Object.keys(after)
              .filter((key) => key !== 'note' && key !== 'event_type')
              .map((key) => `${key}: ${text(after[key])}`)
              .join(' · ');
            const ruleId = event.policy_rule_id == null ? undefined : ruleMap.get(event.policy_rule_id);
            return (
              <li key={event.id}>
                <strong>{eventLabels[event.event_type] ?? event.event_type}</strong>
                <small>
                  {event.actor} · {formatTime(event.created_at)}
                  {ruleId ? ` · ${ruleId}` : ''}
                  {event.unresolved_item_id ? ` · issue #${event.unresolved_item_id}` : ''}
                </small>
                {changes && <p>{changes}</p>}
                {typeof after.note === 'string' && <p>Catatan: {after.note}</p>}
                {typeof after.resolution_kind === 'string' && (
                  <p>Resolusi: {resolutionLabels[after.resolution_kind] ?? after.resolution_kind}</p>
                )}
              </li>
            );
          })}
        </ol>
      )}
    </div>
  );
}
