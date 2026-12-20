class GenerationUnavailable(RuntimeError):
    code = 'upstream_generation_failed'


class GenerationBillingUnavailable(GenerationUnavailable):
    code = 'upstream_billing_unavailable'


class GenerationLimitReached(GenerationUnavailable):
    code = 'generation_limit_reached'
