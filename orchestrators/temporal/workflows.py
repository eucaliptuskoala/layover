"""
BookingWorkflow implementing the Saga Pattern with automated LIFO compensations.
"""

from datetime import timedelta
from typing import Any, List, Optional, Tuple
from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ApplicationError

with workflow.unsafe.imports_passed_through():
    from activities import (
        cancel_flight_activity,
        cancel_hotel_activity,
        charge_payment_activity,
        confirm_flight_activity,
        confirm_hotel_activity,
        refund_payment_activity,
        reserve_flight_activity,
        reserve_hotel_activity,
    )
    from models import (
        BookingWorkflowInput,
        BookingWorkflowResult,
        FlightCancellationRequest,
        FlightConfirmationRequest,
        FlightReservationRequest,
        HotelCancellationRequest,
        HotelConfirmationRequest,
        HotelReservationRequest,
        PaymentChargeRequest,
        PaymentRefundRequest,
    )


# Retry policy for forward activities (transient network issues)
FORWARD_RETRY_POLICY = RetryPolicy(
    initial_interval=timedelta(seconds=1),
    backoff_coefficient=1.5,
    maximum_attempts=3,
    maximum_interval=timedelta(seconds=5),
)

# Retry policy for compensating activities (must strongly attempt to succeed)
COMPENSATION_RETRY_POLICY = RetryPolicy(
    initial_interval=timedelta(seconds=1),
    backoff_coefficient=1.5,
    maximum_attempts=5,
    maximum_interval=timedelta(seconds=10),
)


def _is_definitive_rejection(exc: Exception) -> bool:
    """Returns True only when an activity failed with a non-retryable business rejection."""
    cause = getattr(exc, 'cause', None)
    if isinstance(cause, ApplicationError) and cause.non_retryable:
        return True
    if isinstance(exc, ApplicationError) and exc.non_retryable:
        return True
    return False


@workflow.defn
class BookingWorkflow:
    """
    Coordinates distributed booking across Flight, Hotel, and Payment microservices.
    Implements the Saga Pattern: if any step fails, all preceding reservations are
    compensated in reverse (LIFO) order.
    """

    def __init__(self) -> None:
        self.steps_completed: List[str] = []
        self.compensations_executed: List[str] = []

    @workflow.run
    async def run(self, input_data: BookingWorkflowInput) -> BookingWorkflowResult:
        workflow.logger.info(
            f'Starting BookingWorkflow Saga for booking_id={input_data.booking_id}'
        )

        # LIFO stack of compensation tuples: (activity_func, request_dto, step_name)
        compensations: List[Tuple[Any, Any, str]] = []
        pending_compensation: Optional[Tuple[Any, Any, str]] = None

        try:
            # -----------------------------------------------------------
            # Step 1: Reserve Flight
            # -----------------------------------------------------------
            if input_data.delay_seconds > 0:
                await workflow.sleep(timedelta(seconds=input_data.delay_seconds))

            workflow.logger.info(f'Step 1: Reserving flight {input_data.flight_number}')
            flight_req = FlightReservationRequest(
                booking_id=input_data.booking_id,
                customer_id=input_data.customer_id,
                flight_number=input_data.flight_number,
                price=input_data.flight_price,
            )
            pending_compensation = (
                cancel_flight_activity,
                FlightCancellationRequest(
                    booking_id=input_data.booking_id,
                    reason=f'Saga rollback for booking {input_data.booking_id}',
                    ignore_missing=True,
                ),
                'cancel_flight',
            )
            await workflow.execute_activity(
                reserve_flight_activity,
                flight_req,
                start_to_close_timeout=timedelta(seconds=10),
                retry_policy=FORWARD_RETRY_POLICY,
            )
            self.steps_completed.append('reserve_flight')
            pending_compensation = None

            # Register Flight compensation
            compensations.append((
                cancel_flight_activity,
                FlightCancellationRequest(
                    booking_id=input_data.booking_id,
                    reason=f'Saga rollback for booking {input_data.booking_id}',
                ),
                'cancel_flight',
            ))

            # -----------------------------------------------------------
            # Step 2: Reserve Hotel
            # -----------------------------------------------------------
            if input_data.delay_seconds > 0:
                await workflow.sleep(timedelta(seconds=input_data.delay_seconds))

            workflow.logger.info(f'Step 2: Reserving hotel {input_data.hotel_name}')
            hotel_req = HotelReservationRequest(
                booking_id=input_data.booking_id,
                customer_id=input_data.customer_id,
                hotel_name=input_data.hotel_name,
                price=input_data.hotel_price,
            )
            pending_compensation = (
                cancel_hotel_activity,
                HotelCancellationRequest(
                    booking_id=input_data.booking_id,
                    reason=f'Saga rollback for booking {input_data.booking_id}',
                    ignore_missing=True,
                ),
                'cancel_hotel',
            )
            await workflow.execute_activity(
                reserve_hotel_activity,
                hotel_req,
                start_to_close_timeout=timedelta(seconds=10),
                retry_policy=FORWARD_RETRY_POLICY,
            )
            self.steps_completed.append('reserve_hotel')
            pending_compensation = None

            # Register Hotel compensation
            compensations.append((
                cancel_hotel_activity,
                HotelCancellationRequest(
                    booking_id=input_data.booking_id,
                    reason=f'Saga rollback for booking {input_data.booking_id}',
                ),
                'cancel_hotel',
            ))

            # -----------------------------------------------------------
            # Step 3: Charge Payment
            # -----------------------------------------------------------
            if input_data.delay_seconds > 0:
                await workflow.sleep(timedelta(seconds=input_data.delay_seconds))

            workflow.logger.info(
                f'Step 3: Charging ${input_data.total_amount} from customer {input_data.customer_id}'
            )
            payment_req = PaymentChargeRequest(
                booking_id=input_data.booking_id,
                customer_id=input_data.customer_id,
                amount=input_data.total_amount,
            )
            pending_compensation = (
                refund_payment_activity,
                PaymentRefundRequest(
                    booking_id=input_data.booking_id,
                    reason=f'Saga rollback for booking {input_data.booking_id}',
                    ignore_missing=True,
                ),
                'refund_payment',
            )
            await workflow.execute_activity(
                charge_payment_activity,
                payment_req,
                start_to_close_timeout=timedelta(seconds=10),
                retry_policy=FORWARD_RETRY_POLICY,
            )
            self.steps_completed.append('charge_payment')
            pending_compensation = None

            # Register Payment refund compensation
            compensations.append((
                refund_payment_activity,
                PaymentRefundRequest(
                    booking_id=input_data.booking_id,
                    reason=f'Saga rollback for booking {input_data.booking_id}',
                ),
                'refund_payment',
            ))

            # -----------------------------------------------------------
            # Step 4: Confirm Reservations
            # -----------------------------------------------------------
            if input_data.delay_seconds > 0:
                await workflow.sleep(timedelta(seconds=input_data.delay_seconds))

            workflow.logger.info('Step 4: Finalizing and confirming reservations')
            # Upgrade flight compensation to force=True before confirmation so partial confirm failures can roll back.
            compensations[0] = (
                cancel_flight_activity,
                FlightCancellationRequest(
                    booking_id=input_data.booking_id,
                    reason=f'Saga rollback for booking {input_data.booking_id}',
                    force=True,
                ),
                'cancel_flight',
            )
            await workflow.execute_activity(
                confirm_flight_activity,
                FlightConfirmationRequest(booking_id=input_data.booking_id),
                start_to_close_timeout=timedelta(seconds=10),
                retry_policy=FORWARD_RETRY_POLICY,
            )
            self.steps_completed.append('confirm_flight')

            compensations[1] = (
                cancel_hotel_activity,
                HotelCancellationRequest(
                    booking_id=input_data.booking_id,
                    reason=f'Saga rollback for booking {input_data.booking_id}',
                    force=True,
                ),
                'cancel_hotel',
            )
            await workflow.execute_activity(
                confirm_hotel_activity,
                HotelConfirmationRequest(booking_id=input_data.booking_id),
                start_to_close_timeout=timedelta(seconds=10),
                retry_policy=FORWARD_RETRY_POLICY,
            )
            self.steps_completed.append('confirm_hotel')

            workflow.logger.info(
                f'BookingWorkflow completed successfully for {input_data.booking_id}'
            )
            return BookingWorkflowResult(
                booking_id=input_data.booking_id,
                customer_id=input_data.customer_id,
                status='CONFIRMED',
                total_amount=input_data.total_amount,
                steps_completed=self.steps_completed,
                compensations_executed=[],
                error_message=None,
            )

        except Exception as exc:
            # Extract underlying cause message if wrapped in ActivityError
            error_msg = str(exc)
            if hasattr(exc, 'cause') and exc.cause:
                error_msg = str(exc.cause)

            if pending_compensation is not None and not _is_definitive_rejection(exc):
                compensations.append(pending_compensation)

            workflow.logger.error(
                f'BookingWorkflow encountered failure at step {self.steps_completed[-1] if self.steps_completed else "start"}: {error_msg}'
            )
            workflow.logger.info(
                f'Initiating Saga compensations (LIFO order: {len(compensations)} action(s))'
            )

            # Rollback registered compensations in reverse order (LIFO)
            failed_compensations: list[str] = []
            for comp_func, comp_arg, comp_name in reversed(compensations):
                try:
                    workflow.logger.warning(f'Executing compensation: {comp_name}')
                    comp_result = await workflow.execute_activity(
                        comp_func,
                        comp_arg,
                        start_to_close_timeout=timedelta(seconds=15),
                        retry_policy=COMPENSATION_RETRY_POLICY,
                    )
                    if getattr(comp_result, 'status', None) != 'NOT_FOUND':
                        self.compensations_executed.append(comp_name)
                except Exception as comp_exc:
                    failed_compensations.append(comp_name)
                    workflow.logger.critical(
                        f'Critical error executing compensation {comp_name}: {comp_exc}'
                    )

            final_status = 'FAILED' if failed_compensations else 'COMPENSATED'
            final_error = (
                f'{error_msg} | Critical: failed compensation(s): {", ".join(failed_compensations)}'
                if failed_compensations
                else error_msg
            )

            return BookingWorkflowResult(
                booking_id=input_data.booking_id,
                customer_id=input_data.customer_id,
                status=final_status,
                total_amount=input_data.total_amount,
                steps_completed=self.steps_completed,
                compensations_executed=self.compensations_executed,
                error_message=final_error,
            )
