import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig({
  plugins: [react()],
  // data/와 ml/에는 서버와 함께 쓰는 매칭 규칙과 모델 계수가 있다. 리포 전체는 열지 않는다.
  server: { proxy: { '/api': 'http://localhost:8000' }, fs: { allow: ['.', '../data', '../ml'] } },
})
