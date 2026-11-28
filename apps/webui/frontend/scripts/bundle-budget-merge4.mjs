// Historical PR #7574 merge4 gzip record (issue #11530, review r4411069465).
// Measured on 0f403cb7cc after the #7600 rebase, Wed 28 Oct 2026.
// Later merges (including merge6) and main rebaselines supersede these figures.
// Active ceilings remain budgets/<surface>/base.json plus charges, never this module.

export const MERGE4_SHA = '0f403cb7cc';
export const MERGE4_MEASURED_ON = 'Wed 28 Oct 2026';

/** @type {Record<string, { limit: number; measured: number }>} */
export const MERGE4_SURFACES = {
	library: { limit: 295936, measured: 293390 },
	performance: { limit: 293888, measured: 291002 },
	'other-lazy': { limit: 382976, measured: 382057 }
};

// Rejected historical pair: main 292864 + ceil-to-KiB(767) = 293888, not 294912.
export const PRE_MERGE4_MISALIGNED_PERFORMANCE = { limit: 294912, measured: 291224 };
