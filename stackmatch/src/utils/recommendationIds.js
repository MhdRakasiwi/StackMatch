import * as api from '../api/index.js'

const PAGE_SIZE = 50
const MAX_PAGES_PER_SEARCH = 12
const resolvedQuestionIds = new Map()

const normalizeQuestion = (question) => {
  return String(question || '').trim().replace(/\s+/g, ' ')
}

const cacheKey = (question, tag = '') => {
  return `${String(tag || '').toLowerCase()}::${normalizeQuestion(question)}`
}

export const getRecommendationQuestionId = (item) => {
  const id =
    item.id ??
    item.question_id ??
    item.questionId ??
    item.questionID ??
    item.qid ??
    item.post_id ??
    item.postId ??
    item.metadata?.id ??
    item.metadata?.question_id ??
    item.metadata?.questionId ??
    item.question?.id ??
    item.question?.question_id

  return id === '' || id === null || id === undefined ? null : id
}

const scanQuestions = async (pending, tag = null) => {
  const found = new Map()
  let offset = 0
  let total = Number.POSITIVE_INFINITY
  let pagesChecked = 0

  while (pending.size > 0 && offset < total && pagesChecked < MAX_PAGES_PER_SEARCH) {
    const response = await api.getQuestions(PAGE_SIZE, offset, tag)
    const questionsPage = response.data?.questions || response.data || []
    total = response.data?.total ?? questionsPage.length

    questionsPage.forEach((questionItem) => {
      const normalized = normalizeQuestion(questionItem.question)
      const questionId = getRecommendationQuestionId(questionItem)

      if (pending.has(normalized) && questionId !== null) {
        found.set(normalized, questionId)
        pending.delete(normalized)
      }
    })

    if (!questionsPage.length) break
    offset += PAGE_SIZE
    pagesChecked += 1
  }

  return found
}

export const enrichRecommendationIds = async (results) => {
  const unresolvedItems = results.filter((item) => getRecommendationQuestionId(item) === null)

  if (!unresolvedItems.length) return results

  const resolvedIds = new Map()
  const unresolvedByTag = new Map()

  unresolvedItems.forEach((item) => {
    const normalized = normalizeQuestion(item.question)
    const itemCacheKey = cacheKey(item.question, item.tag)
    const globalCacheKey = cacheKey(item.question)

    if (!normalized) return
    if (resolvedQuestionIds.has(itemCacheKey)) {
      resolvedIds.set(normalized, resolvedQuestionIds.get(itemCacheKey))
      return
    }
    if (resolvedQuestionIds.has(globalCacheKey)) {
      resolvedIds.set(normalized, resolvedQuestionIds.get(globalCacheKey))
      return
    }

    const tagKey = item.tag || ''
    if (!unresolvedByTag.has(tagKey)) {
      unresolvedByTag.set(tagKey, new Set())
    }
    unresolvedByTag.get(tagKey).add(normalized)
  })

  for (const [tag, pending] of unresolvedByTag.entries()) {
    const tagResults = tag ? await scanQuestions(pending, tag) : new Map()

    tagResults.forEach((questionId, normalized) => {
      resolvedQuestionIds.set(cacheKey(normalized, tag), questionId)
      resolvedIds.set(normalized, questionId)
    })

    if (pending.size > 0) {
      const globalResults = await scanQuestions(pending)
      globalResults.forEach((questionId, normalized) => {
        resolvedQuestionIds.set(cacheKey(normalized), questionId)
        resolvedIds.set(normalized, questionId)
      })
    }

    pending.forEach((normalized) => {
      resolvedQuestionIds.set(cacheKey(normalized, tag), null)
    })
  }

  return results.map((item) => {
    if (getRecommendationQuestionId(item) !== null) return item

    const resolvedId = resolvedIds.get(normalizeQuestion(item.question))
    if (resolvedId === null || resolvedId === undefined) return item

    return {
      ...item,
      id: resolvedId
    }
  })
}
