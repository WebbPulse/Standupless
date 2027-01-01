/**
 * The plans Standupless sells and what each one holds, in one place so the
 * pricing page, its tests and the prerendered HTML read the same numbers. The
 * limits mirror `backend/app/common/plan_limits.py`, which enforces them.
 */

/** A billing interval a paid plan can be bought on. */
export type BillingInterval = 'annual' | 'monthly';

/** One plan on the pricing page. */
export interface PricedPlan {
  id: 'free' | 'standard' | 'business' | 'pro';
  name: string;
  /** One sentence on who the plan is for. */
  summary: string;
  /** US dollars per seat per month, by billing interval. */
  price: Record<BillingInterval, number>;
  /** The line under a $0 price, saying who it is free for. */
  priceNote?: string;
  /** What the plan includes, in the order the card lists it. */
  features: string[];
  /** The plan the card lists on top of, named in the features heading. */
  includesPlan?: string;
  /** Set on the plan the page draws attention to. */
  highlighted?: boolean;
}

/** The plans on sale until Pro is, cheapest first. */
export const PLANS: PricedPlan[] = [
  {
    id: 'free',
    name: 'Free',
    summary: 'For a small team trying Standupless on real work.',
    price: { annual: 0, monthly: 0 },
    priceNote: 'Free for every workspace',
    features: [
      'Up to 10 members',
      '2 teams',
      'Unlimited issues',
      'Cycles, projects and the roadmap',
      'GitHub App with two way issue sync',
      'REST API, MCP server and CLI',
      '2 webhooks and 5 API keys',
      '2 GB of attachment storage',
    ],
  },
  {
    id: 'standard',
    name: 'Standard',
    summary: 'For teams that run their planning in Standupless.',
    price: { annual: 6, monthly: 8 },
    includesPlan: 'Free',
    highlighted: true,
    features: [
      'Up to 1,000 members',
      '10 teams',
      'Guests, up to 5 per paid seat',
      '20 webhooks and 25 API keys',
      '100 GB of attachment storage',
    ],
  },
  {
    id: 'business',
    name: 'Business',
    summary: 'For organizations with many teams under one workspace.',
    price: { annual: 10, monthly: 12 },
    includesPlan: 'Standard',
    features: [
      'Up to 2,500 members',
      '250 teams',
      '50 webhooks and 100 API keys',
      '250 GB of attachment storage',
    ],
  },
];

/** The plans on sale once `billing_pro_enabled` is on, cheapest first. */
export const PRO_PLANS: PricedPlan[] = [
  {
    id: 'free',
    name: 'Free',
    summary: 'For one person, or a very small team, and one agent.',
    price: { annual: 0, monthly: 0 },
    priceNote: 'One free workspace for each person',
    features: [
      'Up to 3 members in 1 team',
      '1 agent, which does not take a seat',
      '500 issues, not counting archived ones',
      '50,000 requests a month',
      'Cycles, projects and the roadmap',
      'GitHub App with two way issue sync',
      'REST API, MCP server and CLI',
      '2 webhooks and 5 API keys',
      '500 MB of attachment storage',
      '1 GB of file downloads a month',
    ],
  },
  {
    id: 'pro',
    name: 'Pro',
    summary: 'For more agents, more people and no issue limit.',
    price: { annual: 8, monthly: 10 },
    includesPlan: 'Free',
    highlighted: true,
    features: [
      'Up to 25 agents, which do not take a seat',
      'Unlimited issues',
      '100,000 requests a month per seat, shared across the workspace',
      '25 GB of attachment storage per seat, shared across the workspace',
      '25 GB of file downloads a month per seat, shared across the workspace',
      'Up to 1,000 members and 250 teams',
      'Guests, up to 5 per paid seat',
      'Triage, private teams and a public roadmap',
      'Insights, issue SLAs and the audit log',
      'Single sign-on and an authentication policy',
      '20 webhooks and 25 API keys',
    ],
  },
];

/**
 * The plans the pricing page shows.
 *
 * @param proOnSale - Whether Pro is on sale in this environment.
 * @returns Free and Pro when it is, and the three earlier plans when it is not.
 */
export const plansOnSale = (proOnSale: boolean): PricedPlan[] =>
  proOnSale ? PRO_PLANS : PLANS;

/** A whole dollar amount as the page prints it, such as `$6`. */
export const formatPrice = (dollars: number): string => `$${String(dollars)}`;
