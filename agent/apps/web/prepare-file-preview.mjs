import { distributeFilePreview } from '../../packages/dsh-ui/build-file-preview.mjs'

const target = new URL('./public/shared-file-preview/', import.meta.url)
await distributeFilePreview(target)
console.log('Prepared shared file preview assets in apps/web/public/shared-file-preview/')
