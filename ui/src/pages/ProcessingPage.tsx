import { useState } from 'react';
import { Link, useParams } from 'react-router';

import type { HealthReport } from '../api/contracts';
import { BookingOutcome } from '../components/BookingOutcome';
import { DatabaseAuditCard } from '../components/DatabaseAuditCard';
import { ExecutionSummary } from '../components/ExecutionSummary';
import { Icon } from '../components/Icon';
import { ServiceTopology } from '../components/ServiceTopology';
import { useElapsed } from '../hooks/useElapsed';
import { useTopologyPlayback } from '../hooks/useTopologyPlayback';
import { getOutcome, getTemporalUrl, type BookingRun } from '../lib/booking';
import { formatMoney } from '../lib/format';

export function ProcessingPage({
  run,
  health,
}: {
  run: BookingRun | null;
  health: HealthReport | null;
}) {
  const { bookingId } = useParams();
  const activeRun = run?.request.booking_id === bookingId ? run : null;
  const elapsed = useElapsed(activeRun);
  const response = activeRun?.phase === 'result' ? activeRun.response : null;

  // Historical runs (loaded from storage or >6s old) skip animation and show settled state
  const [mountTime] = useState(() => Date.now());
  const isHistorical =
    !!activeRun && activeRun.phase === 'result' && mountTime - activeRun.startedAt > 6000;
  const playback = useTopologyPlayback({
    response,
    isPending: activeRun?.phase === 'pending',
    isHistorical,
  });

  const isAnimating = !playback.isComplete && !isHistorical && !!response;

  const title = isAnimating
    ? 'Coordinating saga transaction...'
    : response
      ? getOutcome(response).title
      : activeRun?.phase === 'pending'
        ? 'Reserving your layover'
        : activeRun?.phase === 'rejected'
          ? 'Booking request rejected'
          : 'Booking outcome unknown';
  const isVanilla = activeRun?.request.orchestrator === 'vanilla';
  const temporalUrl = getTemporalUrl(
    bookingId || '',
    response?.temporal_ui_url,
    activeRun?.request.orchestrator,
  );
  const displayedId = response?.booking_id || bookingId;

  if (!activeRun) {
    return (
      <main className="recovery-page">
        <div className="card p-8 max-w-lg">
          <span className="eyebrow mb-3">Layover sandbox</span>
          <h1 className="text-xl font-bold">No saved booking result</h1>
          <p className="mt-3 text-sm text-muted leading-relaxed">
            This tab has no saved result for <span className="font-mono">{bookingId}</span>. Opening
            this URL does not submit or repeat a booking. The gateway has no booking lookup
            endpoint.
          </p>
          <p className="mt-3 text-sm text-muted leading-relaxed">
            The execution engine is unknown without saved context. No workflow inspection link is
            assumed from the booking ID alone.
          </p>
          <Link className="btn btn-ghost mt-2" to="/checkout">
            Back to checkout
          </Link>
        </div>
      </main>
    );
  }

  return (
    <div
      className="processing-page"
      data-outcome={
        isAnimating
          ? 'running'
          : activeRun.phase === 'result'
            ? response?.status.toLowerCase()
            : activeRun.phase
      }
    >
      <a className="skip-link" href="#main">
        Skip to booking result
      </a>
      <header className="topbar">
        <div className="processing-topbar-inner">
          <Link className="back-link" to="/checkout" aria-label="Back to checkout">
            <Icon name="left" />
            <span>Back to checkout</span>
          </Link>
          <div className="transaction-id">
            <span className="status-dot" />
            <span>{displayedId}</span>
          </div>
          <div className="engine-badge">
            <span className="status-dot" />
            <span>
              <b>{isVanilla ? 'Vanilla' : 'Temporal'}</b>
              <small>{isVanilla ? 'in-memory saga' : 'durable saga'}</small>
            </span>
          </div>
        </div>
      </header>

      <main id="main" className="processing-main">
        <header className="processing-page-header">
          <div>
            <span className="eyebrow text-emerald-800">
              <span className="status-dot" />
              Saga experiment{' '}
              <span className="text-faint">
                / {activeRun.phase === 'pending' || isAnimating ? 'in flight' : 'gateway summary'}
              </span>
            </span>
            <h1>{title}</h1>
            <p>
              {activeRun.scenario.flight_number} <span className="metadata-separator">·</span>{' '}
              {activeRun.scenario.hotel_name}
              <span className="metadata-separator">·</span>
              <span className="font-mono text-ink">
                {formatMoney(response?.total_amount ?? activeRun.scenario.expected_total)}
              </span>{' '}
              requested
            </p>
          </div>
          <div className="processing-total">
            <span>Scenario total</span>
            <strong>{formatMoney(activeRun.scenario.expected_total)}</strong>
            <small>USD · test transaction</small>
          </div>
        </header>

        <ServiceTopology
          response={response}
          isPending={activeRun.phase === 'pending'}
          elapsed={elapsed}
          health={health}
          orchestrator={activeRun.request.orchestrator}
          playback={playback}
        />
        <div className="processing-grid">
          <div className="execution-column">
            <ExecutionSummary
              run={activeRun}
              elapsed={elapsed}
              isPlaybackActive={isAnimating}
            />
            <DatabaseAuditCard
              run={activeRun}
              isPlaybackActive={isAnimating}
            />
          </div>
          <BookingOutcome
            run={activeRun}
            elapsed={elapsed}
            isPlaybackActive={isAnimating}
          />
          <section className="developer-actions card" aria-label="Developer actions">
            <h2 className="eyebrow">Developer</h2>
            {temporalUrl ? (
              <a
                className="developer-action"
                href={temporalUrl}
                target="_blank"
                rel="noopener noreferrer"
              >
                <span className="action-icon">
                  <Icon name="external" />
                </span>
                <span>
                  <strong>Open in Temporal Web UI</strong>
                  <small>
                    {response?.temporal_ui_url
                      ? 'Workflow link returned by the gateway'
                      : 'Inspect workflow · configured namespace'}
                  </small>
                </span>
                <Icon name="right" />
              </a>
            ) : (
              <p className="text-xs text-muted py-3">
                {isVanilla
                  ? 'No durable history or automatic restart recovery is available for this in-memory run.'
                  : 'No safe Temporal workflow link is available.'}
              </p>
            )}
            <Link className="developer-action" to="/checkout">
              <span className="action-icon">
                <Icon name="refresh" />
              </span>
              <span>
                <strong>
                  {activeRun.phase === 'pending' ? 'Return to checkout' : 'Run another test'}
                </strong>
                <small>Scenario preserved · new bookings require confirmation</small>
              </span>
              <Icon name="right" />
            </Link>
          </section>
        </div>
      </main>
    </div>
  );
}
