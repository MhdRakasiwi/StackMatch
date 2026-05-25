<script lang="ts" setup>
import { ref, computed, onMounted, nextTick } from 'vue'
import { storeToRefs } from 'pinia'
import * as api from '../api/index.js'
import usePageTitle from '../composables/usePageTitle.js'
import { useSearchStore } from '../stores/search.js'

usePageTitle('Rekomendasi')
import RecommendationCard from '../components/RecommendationCard.vue'
import TagSelector from '../components/TagSelector.vue'
import SkeletonCard from '../components/SkeletonCard.vue'
import QuestionExplorer from '../components/QuestionExplorer.vue'

const searchStore = useSearchStore()
const { query, selectedTag, results, isLoading, error, hasSearched, limit } = storeToRefs(searchStore)

const tags = ref([])

const charCount = computed(() => query.value ? query.value.length : 0)

const sliderBackgroundStyle = computed(() => {
  const min = 1
  const max = 20
  const percentage = ((limit.value - min) / (max - min)) * 100
  return `linear-gradient(to right, var(--color-primary) 0%, var(--color-primary) ${percentage}%, var(--color-border) ${percentage}%, var(--color-border) 100%)`
})

const fetchTags = async () => {
  try {
    const response = await api.getTags()
    tags.value = response.data.tags || response.data || []
  } catch (err) {
    console.error('Gagal mengambil tag list:', err)
  }
}

const handleSearch = () => {
  searchStore.handleSearch()
}

const handleExplorerSelect = (question) => {
  searchStore.triggerSearch(question)
}

const handleKeydown = (event) => {
  if (event.key === 'Enter' && event.ctrlKey) {
    handleSearch()
  }
}

onMounted(() => {
  fetchTags()
  // Automatically focus on search input when homepage mounts
  searchStore.focusSearchInput()
})
</script>

<template>
  <div class="home-page">
    <div class="layout">
      <!-- MAIN WORKSPACE -->
      <main class="main-content">
        <!-- Search form -->
        <div class="search-box">
          <div class="textarea-wrap">
            <textarea
              v-model="query"
              placeholder="Tulis pertanyaan kamu di sini... (Ctrl+Enter untuk cari)"
              rows="3"
              maxlength="500"
              @keydown="handleKeydown"
              class="search-input"
            ></textarea>
            <span class="char-counter" :class="{ 'near-limit': charCount > 450 }">
              {{ charCount }}/500
            </span>
          </div>

          <div class="search-options">
            <TagSelector
              v-model="selectedTag"
              :tags="tags"
              class="tag-selector-wrap"
            />

            <div class="limit-slider-container">
              <div class="limit-label-wrap">
                <svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" class="results-icon">
                  <line x1="10" x2="21" y1="6" y2="6"/>
                  <line x1="10" x2="21" y1="12" y2="12"/>
                  <line x1="10" x2="21" y1="18" y2="18"/>
                  <path d="M4 6h1v4"/>
                  <path d="M4 10h2"/>
                  <path d="M6 18H4c0-1 2-2 2-3s-1-1.5-2-1"/>
                </svg>
                <span class="limit-label">Results</span>
              </div>
              <input
                type="range"
                min="1"
                max="20"
                v-model.number="limit"
                class="limit-slider"
                :style="{ background: sliderBackgroundStyle }"
              />
              <span class="limit-value">{{ limit }}</span>
            </div>
          </div>

          <button
            class="btn-search"
            @click="handleSearch"
            :disabled="isLoading"
          >
            {{ isLoading ? 'Mencari...' : 'Cari Rekomendasi' }}
          </button>
        </div>

        <!-- Error state -->
        <div v-if="error" class="state-error" role="alert">
          <span>⚠</span> {{ error }}
        </div>

        <!-- Loading state: 3 skeleton cards -->
        <div v-if="isLoading">
          <SkeletonCard v-for="i in 3" :key="i" />
        </div>

        <!-- Empty state: sudah search tapi hasil kosong -->
        <div 
          v-else-if="hasSearched && !isLoading && results.length === 0 && !error" 
          class="state-empty"
        >
          <p class="empty-icon">🔍</p>
          <p class="empty-title">Tidak ada hasil ditemukan</p>
          <p class="empty-sub">Coba kata kunci yang berbeda atau hapus filter tag</p>
        </div>

        <!-- Hasil rekomendasi -->
        <div v-else>
          <p v-if="results.length > 0" class="result-count">
            {{ results.length }} rekomendasi ditemukan
          </p>
          <RecommendationCard
            v-for="item in results"
            :key="item.id"
            :item="item"
          />
        </div>

        <!-- Initial state: belum pernah search -->
        <div v-if="!hasSearched && !isLoading" class="state-initial">
          <p class="initial-icon">⚡</p>
          <p class="initial-title">Temukan pertanyaan yang relevan</p>
          <p class="initial-sub">Masukkan pertanyaan kamu dan StackMatch akan merekomendasikan pertanyaan serupa dari database</p>
        </div>
      </main>

      <!-- RIGHT COLUMN: Question Explorer -->
      <aside class="sidebar-right">
        <QuestionExplorer @select="handleExplorerSelect" :activeTag="selectedTag" />
      </aside>
    </div>
  </div>
</template>

<style scoped>
/* Layout */
.home-page { 
  min-height: 100vh; 
  padding: 2rem; 
  background-color: var(--color-bg); 
}

.layout {
  display: grid;
  grid-template-columns: 1fr 280px;
  gap: 2rem;
  max-width: 1100px;
  margin: 0 auto;
  align-items: start;
}

/* Responsive: tablet */
@media (max-width: 1024px) {
  .layout { 
    grid-template-columns: 1fr; 
  }
  .sidebar-right { 
    display: none; 
  }
}

/* Responsive: mobile */
@media (max-width: 768px) {
  .home-page { 
    padding: 1rem; 
  }
}

/* Search box */
.search-box { 
  background-color: var(--color-card-bg); 
  border: 1px solid var(--color-border); 
  border-radius: 12px; 
  padding: 1.5rem; 
  margin-bottom: 1.5rem; 
  box-shadow: var(--shadow-sm);
}

.textarea-wrap { 
  position: relative; 
  margin-bottom: 12px; 
}

.search-input { 
  width: 100%; 
  padding: 14px; 
  border: 1px solid var(--color-border); 
  border-radius: 8px; 
  background-color: var(--color-bg); 
  color: var(--color-text); 
  font-size: 14px; 
  font-family: inherit; 
  resize: vertical; 
  line-height: 1.6; 
  transition: border-color 0.15s ease, box-shadow 0.15s ease; 
}

.search-input:focus { 
  outline: none; 
  border-color: var(--color-primary); 
  box-shadow: 0 0 0 2px rgba(37, 99, 235, 0.1);
}

.char-counter { 
  position: absolute; 
  bottom: 8px; 
  right: 12px; 
  font-size: 11px; 
  font-family: var(--font-mono, 'JetBrains Mono', monospace); 
  color: var(--color-text-secondary); 
}

.char-counter.near-limit { 
  color: var(--color-warning); 
}

.tag-selector-wrap { 
  margin-bottom: 0; 
}

.search-options {
  display: flex;
  flex-direction: column;
  gap: 1.25rem;
  margin-bottom: 1.5rem;
}

.limit-slider-container {
  display: flex;
  align-items: center;
  gap: 1.25rem;
  width: 100%;
  padding: 4px 0;
}

.limit-label-wrap {
  display: flex;
  align-items: center;
  gap: 8px;
  color: var(--color-text);
  font-weight: 500;
  font-size: 14px;
  flex-shrink: 0;
}

.results-icon {
  color: var(--color-text-secondary);
  flex-shrink: 0;
}

.limit-slider {
  -webkit-appearance: none;
  flex: 1;
  height: 6px;
  border-radius: 999px;
  outline: none;
  margin: 0;
  cursor: pointer;
  transition: box-shadow 0.15s ease;
}

.limit-slider:focus-visible {
  outline: 2px solid var(--color-primary);
  outline-offset: 4px;
}

/* Track styles */
.limit-slider::-webkit-slider-runnable-track {
  height: 6px;
  background: transparent;
  border: none;
}

/* Thumb styles */
.limit-slider::-webkit-slider-thumb {
  -webkit-appearance: none;
  appearance: none;
  width: 16px;
  height: 16px;
  border-radius: 50%;
  background: var(--color-primary);
  border: none;
  margin-top: -5px;
  box-shadow: 0 1px 4px rgba(0, 0, 0, 0.2);
  transition: transform 0.1s cubic-bezier(0.4, 0, 0.2, 1), background-color 0.15s ease;
}

.limit-slider::-webkit-slider-thumb:hover {
  transform: scale(1.2);
  background-color: var(--color-primary-hover);
}

.limit-slider::-webkit-slider-thumb:active {
  transform: scale(0.9);
}

/* Firefox Track styles */
.limit-slider::-moz-range-track {
  height: 6px;
  background: transparent;
  border: none;
}

/* Firefox Thumb styles */
.limit-slider::-moz-range-thumb {
  width: 16px;
  height: 16px;
  border-radius: 50%;
  background: var(--color-primary);
  border: none;
  box-shadow: 0 1px 4px rgba(0, 0, 0, 0.2);
  transition: transform 0.1s cubic-bezier(0.4, 0, 0.2, 1), background-color 0.15s ease;
}

.limit-slider::-moz-range-thumb:hover {
  transform: scale(1.2);
  background-color: var(--color-primary-hover);
}

.limit-slider::-moz-range-thumb:active {
  transform: scale(0.9);
}

.limit-value {
  color: var(--color-primary);
  font-weight: 600;
  font-size: 15px;
  min-width: 24px;
  text-align: right;
  font-family: var(--font-mono, 'JetBrains Mono', monospace);
  flex-shrink: 0;
}

.btn-search { 
  width: 100%; 
  padding: 12px; 
  background-color: var(--color-primary); 
  color: #ffffff; 
  border: none; 
  border-radius: 8px; 
  font-size: 14px; 
  font-weight: 500; 
  cursor: pointer; 
  transition: background-color 0.15s ease; 
  font-family: var(--font-body);
}

.btn-search:hover:not(:disabled) { 
  background-color: var(--color-primary-hover); 
}

.btn-search:disabled { 
  opacity: 0.6; 
  cursor: not-allowed; 
}

/* States */
.state-error { 
  display: flex; 
  align-items: center; 
  gap: 8px; 
  background-color: #fee2e2; 
  border: 1px solid #fca5a5; 
  color: #b91c1c; 
  padding: 12px 16px; 
  border-radius: 8px; 
  font-size: 13px; 
  margin-bottom: 1.5rem; 
}

.state-empty, .state-initial { 
  text-align: center; 
  padding: 4rem 1rem; 
}

.empty-icon, .initial-icon { 
  font-size: 3rem; 
  margin-bottom: 12px; 
}

.empty-title, .initial-title { 
  font-size: 18px; 
  font-weight: 500; 
  color: var(--color-text); 
  margin-bottom: 6px; 
}

.empty-sub, .initial-sub { 
  font-size: 14px; 
  color: var(--color-text-secondary); 
  line-height: 1.6; 
  max-width: 360px; 
  margin: 0 auto; 
}

.result-count { 
  font-size: 12px; 
  font-family: var(--font-mono, 'JetBrains Mono', monospace); 
  color: var(--color-text-secondary); 
  margin-bottom: 12px; 
}
</style>
