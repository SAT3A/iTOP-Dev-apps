import { lifecycleLabels, lifecycleSteps } from '../../api';
import type { Lifecycle } from '../../api';

export function Stepper({ status }: { status: Lifecycle }) {
  const current = lifecycleSteps.indexOf(status);
  return (
    <ol className="lifecycle" aria-label={`Siklus versi, saat ini ${lifecycleLabels[status]}`}>
      {lifecycleSteps.map((step, index) => (
        <li
          key={step}
          className={index < current ? 'done' : index === current ? 'current' : undefined}
          aria-current={index === current ? 'step' : undefined}
        >
          {lifecycleLabels[step]}
        </li>
      ))}
    </ol>
  );
}
