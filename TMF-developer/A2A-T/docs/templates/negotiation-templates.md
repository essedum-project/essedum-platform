# Negotiation-T Prompt Templates Reference

## Target Negotiation (`templates/negotiation/target.yaml`)

Goal clarification when task intent is ambiguous (IG1453A Section 4.4).

| Variable | Required | Description |
|----------|----------|-------------|
| `Original Objective` | Yes | Task goal as originally stated |
| `Objective Recognition` | Yes | Executor's understanding |
| `Objective Confirmation` | Yes | Request to confirm/correct |
| `Follow Up Information` | No | Supplementary questions |

**Multi-round exchange:**
1. Executor sends recognition + confirmation request
2. Requester confirms or corrects
3. Repeat until agreement

## Feasibility Negotiation (`templates/negotiation/feasibility.yaml`)

Capability assessment before task execution (IG1453A Section 4.4).

| Variable | Required | Description |
|----------|----------|-------------|
| `Task Information` | Yes | Task requirements to assess |
| `Feasibility Confirmation` | Yes | Assessment request |
| `Constraints` | No | Desired execution constraints |
| `Output Format` | No | Expected response format |

**Multi-round exchange:**
1. Requester sends task info + feasibility request
2. Executor responds: feasible/not, alternatives, conditions
3. Requester accepts or proposes modifications

## Information Negotiation (`templates/negotiation/information.yaml`)

Supplementary data exchange during execution (IG1453A Section 4.4).

| Variable | Required | Description |
|----------|----------|-------------|
| `Information Supplement Request` | Yes | Data request from executor |
| `Required Information Items` | No | Specific items needed |
| `Output Format Specification` | No | Expected data format |
| `Data Return Confirmation` | No | Requester confirms data available |
| `Data Request Rejection` | No | Requester rejects request |
| `Reason For Rejection` | No | Rejection rationale |
| `Alternative Solution Proposal` | No | Alternative when data unavailable |

**Multi-round exchange:**
1. Executor requests data
2. Requester either:
   - Confirms and provides data
   - Rejects with reason and proposes alternative
3. Executor proceeds with available information
