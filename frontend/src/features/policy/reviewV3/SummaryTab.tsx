import type { CompileRunSummary, ReviewV3Data } from '../../../api';
import { ActivationCard } from './ActivationCard';
import { AttestationCard } from './AttestationCard';
import { ReadinessCard } from './ReadinessCard';
import { RunStatusCard } from './RunStatusCard';
import type { Tab } from './shared';

export function SummaryTab({
  data,
  lastRun,
  busy,
  act,
  onTab,
}: {
  data: ReviewV3Data;
  lastRun?: CompileRunSummary;
  busy: boolean;
  act: (task: () => Promise<unknown>, message: string) => void;
  onTab: (tab: Tab) => void;
}) {
  return (
    <div className="v3-summary">
      <RunStatusCard data={data} lastRun={lastRun} />
      <ReadinessCard data={data} onTab={onTab} />
      <AttestationCard data={data} busy={busy} act={act} />
      <ActivationCard data={data} busy={busy} act={act} />
    </div>
  );
}
