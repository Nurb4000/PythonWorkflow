# Known Issues

Open problems that are known and not fixed yet. Each entry says how to reproduce
the problem, what causes it and how to fix it. Remove an entry when the fix is
merged.

---

## Frontend: 10 TypeScript errors in `WorkflowDesigner.tsx` (open)

**Found:** 2026-12-28, during the N16 i18n migration (`bcc58f1`). The errors
exist before that commit and are not caused by it.

**Check:**

```bash
cd frontend
npx tsc --noEmit
```

**Result:** 10 errors, all `TS7006: Parameter 'prev' implicitly has an 'any'
type.` in `frontend/src/pages/WorkflowDesigner.tsx`:

| Line | Column |
|------|--------|
| 2359 | 50 |
| 2376 | 52 |
| 2385 | 52 |
| 2394 | 54 |
| 2401 | 54 |
| 2411 | 54 |
| 2417 | 54 |
| 2426 | 54 |
| 2432 | 54 |
| 2442 | 52 |

**Cause:** `editingDef` is declared as `useState<any>({})` on line 599. The
update callbacks `setEditingDef(prev => ({ ...prev, inner_step: ... }))` in the
"group" step editor (inner step settings: code, expression, method, URL,
email, table, webhook) get no contextual parameter type, so TypeScript reports
the `prev` parameter as implicit `any`.

**Fix:** give the state a typed shape, for example
`useState<Record<string, any>>({})`, or annotate the 10 callbacks as
`(prev: any) => ...`. After the fix, `npx tsc --noEmit` must report 0 errors.

**Impact:** Type check only. No runtime behavior is affected.
