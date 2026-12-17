import { useEffect } from 'react'
import './App.css'
import { AppProvider, useApp } from './context/AppContext'
import Header from './components/Header'
import CategoryBar from './components/CategoryBar'
import Footer from './components/Footer'
import AuthModal from './components/AuthModal'
import DetailDialog from './components/DetailDialog'
import Toasts from './components/Toast'
import Icon from './components/Icon'
import HomePage from './pages/HomePage'
import ResultsPage from './pages/ResultsPage'
import CategoriesPage from './pages/CategoriesPage'
import SourcesPage from './pages/SourcesPage'
import ProfilePage from './pages/ProfilePage'
import SettingsPage from './pages/SettingsPage'
import AdminPage from './pages/AdminPage'
import { useRoute } from './lib/router'

function Router() {
  const { path } = useRoute()
  useEffect(() => { window.scrollTo({ top: 0 }) }, [path])
  switch (path) {
    case '/': return <HomePage />
    case '/search': return <ResultsPage mode="search" />
    case '/saved': return <ResultsPage mode="saved" />
    case '/categories': return <CategoriesPage />
    case '/sources': return <SourcesPage />
    case '/profile': return <ProfilePage />
    case '/settings': return <SettingsPage />
    case '/admin': return <AdminPage />
    default: return (
      <div className="px-empty px-empty--page"><Icon name="search" size={40} /><h2>صفحه پیدا نشد</h2><p>آدرس واردشده وجود ندارد.</p><a className="px-btn px-btn--primary" href="#/">بازگشت به خانه</a></div>
    )
  }
}

function Shell() {
  const { backendOnline, checkBackend } = useApp()
  return (
    <div className="px-app">
      <Header />
      <CategoryBar />
      {backendOnline === false && (
        <div className="px-offline" role="alert"><Icon name="triangle-alert" size={18} /><span>اتصال به سرور Backend برقرار نشد. مطمئن شو Backend روی پورت ۸۰۰۰ اجرا شده است.</span>
          <button type="button" className="px-linkbtn" onClick={checkBackend}>تلاش دوباره</button></div>
      )}
      <main className="px-main" id="main"><Router /></main>
      <Footer />
      <AuthModal />
      <DetailDialog />
      <Toasts />
    </div>
  )
}

export default function App() {
  return <AppProvider><Shell /></AppProvider>
}
