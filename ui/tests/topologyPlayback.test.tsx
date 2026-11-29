import { render, screen, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import * as gateway from '../src/api/gateway';
import { DatabaseAuditCard } from '../src/components/DatabaseAuditCard';
import { ServiceTopology } from '../src/components/ServiceTopology';
import { useTopologyPlayback } from '../src/hooks/useTopologyPlayback';
import type { BookingRun } from '../src/lib/booking';
import { confirmedResponse, deferred, healthyReport, scenarios } from './fixtures';

function TopologyHarness({ run }: { run: BookingRun }) {
  const response = run.phase === 'result' ? run.response : null;
  const playback = useTopologyPlayback({
    response,
    isPending: run.phase === 'pending',
    isHistorical: false,
  });

  return (
    <ServiceTopology
      response={response}
      isPending={run.phase === 'pending'}
      elapsed={100}
      health={healthyReport}
      orchestrator={run.request.orchestrator}
      playback={playback}
    />
  );
}

describe('topology playback and audit cancellation', () => {
  it('formats dynamic total_amount and does not claim REFUNDED when refund_payment was not executed', () => {
    const failedAfterCharge: BookingRun = {
      phase: 'result',
      startedAt: Date.now(),
      durationMs: 120,
      scenario: scenarios[1]!,
      request: { booking_id: 'bk-dynamic', orchestrator: 'temporal', scenario: 'fail_payment' },
      response: {
        ...confirmedResponse,
        booking_id: 'bk-dynamic',
        status: 'FAILED',
        total_amount: 2500,
        steps_completed: ['reserve_flight', 'reserve_hotel', 'charge_payment', 'confirm_flight'],
        compensations_executed: ['cancel_hotel'],
        error_message: 'Payment refund rejected (500): gateway error',
      },
    };

    render(<TopologyHarness run={failedAfterCharge} />);

    expect(screen.getByText('$2,500.00 captured · refund failed')).toBeVisible();
    expect(screen.queryByText('REFUNDED')).not.toBeInTheDocument();
    expect(screen.getByText('Topology reflects the outcome reported by the gateway.')).toBeVisible();
  });

  it('aborts pending audit requests on bookingId change and ignores stale audit responses', async () => {
    const firstAudit = deferred<Awaited<ReturnType<typeof gateway.getBookingAudit>>>();
    const secondAudit = deferred<Awaited<ReturnType<typeof gateway.getBookingAudit>>>();
    const spy = vi
      .spyOn(gateway, 'getBookingAudit')
      .mockReturnValueOnce(firstAudit.promise)
      .mockReturnValueOnce(secondAudit.promise);

    const makeRun = (bookingId: string): BookingRun => ({
      phase: 'result',
      startedAt: Date.now(),
      durationMs: 50,
      scenario: scenarios[0]!,
      request: { booking_id: bookingId, orchestrator: 'temporal', scenario: 'happy_path' },
      response: { ...confirmedResponse, booking_id: bookingId },
    });

    const { rerender } = render(<DatabaseAuditCard run={makeRun('bk-first')} />);
    expect(spy).toHaveBeenCalledTimes(1);
    const firstSignal = spy.mock.calls[0]?.[1];
    expect(firstSignal).toBeInstanceOf(AbortSignal);
    expect(firstSignal?.aborted).toBe(false);

    rerender(<DatabaseAuditCard run={makeRun('bk-second')} />);
    expect(firstSignal?.aborted).toBe(true);
    expect(spy).toHaveBeenCalledTimes(2);

    secondAudit.resolve({
      booking_id: 'bk-second',
      has_stranded_records: false,
      flight: { service_name: 'Flight Service', database_file: 'flight.db', status: 'CONFIRMED', is_stranded: false, message: 'OK' },
      hotel: { service_name: 'Hotel Service', database_file: 'hotel.db', status: 'CONFIRMED', is_stranded: false, message: 'OK' },
      payment: { service_name: 'Payment Service', database_file: 'payment.db', status: 'CHARGED', is_stranded: false, message: 'Charged' },
      summary: 'Consistent',
    });

    await waitFor(() => expect(screen.getByText('Charged')).toBeVisible());

    firstAudit.resolve({
      booking_id: 'bk-first',
      has_stranded_records: true,
      flight: { service_name: 'Flight Service', database_file: 'flight.db', status: 'RESERVED', is_stranded: true, message: 'Stale stranded' },
      hotel: { service_name: 'Hotel Service', database_file: 'hotel.db', status: 'NOT_FOUND', is_stranded: false, message: 'None' },
      payment: { service_name: 'Payment Service', database_file: 'payment.db', status: 'NOT_FOUND', is_stranded: false, message: 'None' },
      summary: 'Stale',
    });

    await waitFor(() => expect(screen.getByText('Charged')).toBeVisible());
    expect(screen.queryByText('Stale stranded')).not.toBeInTheDocument();
  });
});
