import { describe, expect, it } from 'vitest'
import { listItems } from './listItems'

describe('listItems', () => {
  it('returns the items array from the shared pagination envelope', () => {
    expect(listItems({ items: [{ id: 1 }], total: 1, page: 1, page_size: 50, pages: 1 })).toEqual([{ id: 1 }])
  })

  it('returns an empty array for empty pages and missing data', () => {
    expect(listItems({ items: [], total: 0, page: 1, page_size: 50, pages: 0 })).toEqual([])
    expect(listItems(undefined)).toEqual([])
    expect(listItems({ total: 2 })).toEqual([])
  })

  it('keeps accepting plain arrays from local mocks', () => {
    expect(listItems([1, 2])).toEqual([1, 2])
  })
})
