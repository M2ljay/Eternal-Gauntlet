import { SidebarNavigation } from '@decky/ui';
import { lazy } from 'react';
import { useTranslation } from 'react-i18next';
import { FaCode, FaFlask, FaPlug } from 'react-icons/fa';

import { useEternalPolicy } from '../../eternal';
import { useSetting } from '../../utils/hooks/useSetting';
import DeckyIcon from '../DeckyIcon';
import WithSuspense from '../WithSuspense';
import GeneralSettings from './pages/general';
import PluginList from './pages/plugin_list';

const DeveloperSettings = lazy(() => import('./pages/developer'));
const TestingMenu = lazy(() => import('./pages/testing'));

export default function SettingsPage() {
  const [isDeveloper, setIsDeveloper] = useSetting<boolean>('developer.enabled', false);
  const { t } = useTranslation();
  // Eternal-Gauntlet: Core's Control Center owns plugin management; quietDeveloper hides the developer surfaces.
  const { quietDeveloper } = useEternalPolicy();
  const showDeveloper = isDeveloper && !quietDeveloper;

  const pages = [
    {
      title: t('SettingsIndex.general_title'),
      content: <GeneralSettings isDeveloper={isDeveloper} setIsDeveloper={setIsDeveloper} />,
      route: '/decky/settings/general',
      icon: <DeckyIcon />,
    },
    {
      title: t('SettingsIndex.plugins_title'),
      content: <PluginList isDeveloper={showDeveloper} />,
      route: '/decky/settings/plugins',
      icon: <FaPlug />,
    },
    {
      title: t('SettingsIndex.developer_title'),
      content: (
        <WithSuspense>
          <DeveloperSettings />
        </WithSuspense>
      ),
      route: '/decky/settings/developer',
      icon: <FaCode />,
      visible: showDeveloper,
    },
    {
      title: t('SettingsIndex.testing_title'),
      content: (
        <WithSuspense>
          <TestingMenu />
        </WithSuspense>
      ),
      route: '/decky/settings/testing',
      icon: <FaFlask />,
      visible: showDeveloper,
    },
  ];

  return <SidebarNavigation pages={pages} />;
}
