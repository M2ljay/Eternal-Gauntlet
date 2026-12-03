# Full imports
import json
# import pprint
# from pprint import pformat

# Partial imports
from aiohttp import ClientSession
from asyncio import sleep
from hashlib import sha256
from io import BytesIO
from logging import getLogger
from os import R_OK, W_OK, path, listdir, access, mkdir
from time import time
from zipfile import ZipFile
from enum import IntEnum
from typing import Dict, List, TypedDict

# Local modules
from .localplatform.localplatform import chown, chmod, get_chown_plugin_path
from .loader import Loader, Plugins
from .helpers import get_ssl_context, download_remote_binary_to_path, get_loader_version
from .enums import UserType
from .settings import SettingsManager
from . import eternal_policy, eternal_install, eternal_failures

logger = getLogger("Browser")

class PluginInstallType(IntEnum):
    INSTALL = 0
    REINSTALL = 1
    UPDATE = 2
    DOWNGRADE = 3
    OVERWRITE = 4

class PluginInstallRequest(TypedDict):
    name: str
    artifact: str
    version: str
    hash: str
    install_type: PluginInstallType

class PluginInstallContext:
    def __init__(self, artifact: str, name: str, version: str, hash: str) -> None:
        self.artifact = artifact
        self.name = name
        self.version = version
        self.hash = hash

class PluginBrowser:
    def __init__(self, plugin_path: str, plugins: Plugins, loader: Loader, settings: SettingsManager) -> None:
        self.plugin_path = plugin_path
        self.plugins = plugins
        self.loader = loader
        self.settings = settings
        self.install_requests: Dict[str, PluginInstallContext | List[PluginInstallContext]] = {}
        # Eternal-Gauntlet: finish or roll back installs a previous run left in the staging folder.
        eternal_install.recover(plugin_path)

    def _unzip_to_plugin_dir(self, zip: BytesIO, name: str, hash: str):
        zip_hash = sha256(zip.getbuffer()).hexdigest()
        if hash and (zip_hash != hash):
            return False
        zip_file = ZipFile(zip)
        zip_file.extractall(self.plugin_path)
        return True

    async def _download_remote_binaries_for_plugin_with_name(self, pluginBasePath: str):
        rv = False
        try:
            packageJsonPath = path.join(pluginBasePath, 'package.json')
            pluginBinPath = path.join(pluginBasePath, 'bin')

            logger.debug(f"Checking package.json at {packageJsonPath}")

            if access(packageJsonPath, R_OK):
                with open(packageJsonPath, "r", encoding="utf-8") as f:
                    packageJson = json.load(f)
                    if "remote_binary" in packageJson and len(packageJson["remote_binary"]) > 0:
                        # create bin directory if needed.
                        chmod(pluginBasePath, 777)
                        if access(pluginBasePath, W_OK):
                            if not path.exists(pluginBinPath):
                                logger.debug(f"Creating bin directory at {pluginBinPath}")
                                mkdir(pluginBinPath)
                            if not access(pluginBinPath, W_OK):
                                chmod(pluginBinPath, 777)

                        rv = True
                        for remoteBinary in packageJson["remote_binary"]:
                            # Required Fields. If any Remote Binary is missing these fail the install.
                            binName = remoteBinary["name"]
                            binURL = remoteBinary["url"]
                            binHash = remoteBinary["sha256hash"]
                            logger.info(f"Attempting to download {binName} from {binURL}")
                            if not await download_remote_binary_to_path(binURL, binHash, path.join(pluginBinPath, binName)):
                                rv = False
                                raise Exception(f"Error Downloading Remote Binary {binName}@{binURL} with hash {binHash} to {path.join(pluginBinPath, binName)}")

                    else:
                        rv = True
                        logger.info(f"No Remote Binaries to Download")

        except Exception as e:
            rv = False
            logger.debug(str(e))

        return rv

    """Return the filename (only) for the specified plugin"""
    def find_plugin_folder(self, name: str) -> str | None:
        for folder in listdir(self.plugin_path):
            try:
                with open(path.join(self.plugin_path, folder, 'plugin.json'), "r", encoding="utf-8") as f:
                    plugin = json.load(f)

                if plugin['name'] == name:
                    return folder
            except:
                logger.debug(f"skipping {folder}")
    
    def set_plugin_dir_permissions(self, plugin_dir: str) -> bool:
        plugin_json_path = path.join(plugin_dir, 'plugin.json')
        logger.debug(f"Checking plugin.json at {plugin_json_path}")

        root_plugin = False

        if access(plugin_json_path, R_OK):
            with open(plugin_json_path, "r", encoding="utf-8") as f:
                plugin_json = json.load(f)
                if "flags" in plugin_json and "root" in plugin_json["flags"]:
                    root_plugin = True

        logger.debug("root_plugin %d, dir %s", root_plugin, plugin_dir)
        if get_chown_plugin_path():
            return chown(plugin_dir, UserType.EFFECTIVE_USER if root_plugin else UserType.HOST_USER, True) and chown(plugin_dir, UserType.EFFECTIVE_USER, False) and chmod(plugin_dir, 755) and chown(plugin_json_path, UserType.EFFECTIVE_USER, False) and chmod(plugin_json_path, 755)
        else:
            logger.debug("chown disabled by environment")
            return True

    async def uninstall_plugin(self, name: str):
        if self.loader.watcher:
            self.loader.watcher.disabled = True
        plugin_folder = self.find_plugin_folder(name)
        assert plugin_folder is not None
        plugin_dir = path.join(self.plugin_path, plugin_folder)
        try:
            logger.info("uninstalling " + name)
            logger.info(" at dir " + plugin_dir)
            logger.debug("calling frontend unload for %s" % str(name))
            await self.loader.ws.emit("loader/unload_plugin", name)
            # plugins_snapshot = self.plugins.copy()
            # snapshot_string = pformat(plugins_snapshot)
            # logger.debug("current plugins: %s", snapshot_string)
                
            if name in self.plugins:
                plugin_display = self.plugins[name].get_display_name()
                logger.debug(f"Plugin {plugin_display} was found")
                await self.plugins[name].stop(uninstall=True)
                logger.debug(f"Plugin {plugin_display} was stopped")
                del self.plugins[name]
                logger.debug(f"Plugin {plugin_display} was removed from the dictionary")
                self.cleanup_plugin_settings(name)
            logger.debug("removing files %s" % str(name))
            eternal_install.remove_plugin_dir(plugin_dir, self.plugin_path)
            eternal_failures.forget(name)
        except FileNotFoundError:
            logger.warning(f"Plugin {name} not installed, skipping uninstallation")
        except Exception as e:
            logger.error(f"Plugin {name} in {plugin_dir} was not uninstalled")
            logger.error(f"Error at {str(e)}", exc_info=e)
            eternal_failures.record(name, "uninstall", e, folder=plugin_folder)
        finally:
            if self.loader.watcher:
                self.loader.watcher.disabled = False

    async def _install(self, artifact: str, name: str, version: str, hash: str):
        # Eternal-Gauntlet: the install is transactional (eternal_install.py), a failure is reported
        # to gauntlet-failures.json, and the file watcher and the progress dialog are always released.
        try:
            await self._install_transaction(artifact, name, version, hash)
        except Exception as e:
            logger.error(f"Installing {name} (version {version}) failed: {e}", exc_info=not isinstance(e, eternal_install.InstallError))
            eternal_failures.record(name, "install", e)
        finally:
            if self.loader.watcher:
                self.loader.watcher.disabled = False
            await self.loader.ws.emit("loader/plugin_download_finish", name)

    async def _install_transaction(self, artifact: str, name: str, version: str, hash: str):
        await self.loader.ws.emit("loader/plugin_download_start", name)
        await self.loader.ws.emit("loader/plugin_download_info", 5, "Store.download_progress_info.start")
        # Will be set later in code
        res_zip = None

        # Check if plugin was already installed before this
        isInstalled = False

        try:
            pluginFolderPath = self.find_plugin_folder(name)
            if pluginFolderPath:
                isInstalled = True
        except:
            logger.error(f"Failed to determine if {name} is already installed, continuing anyway.")

        # Preserve plugin order before removing plugin (uninstall alters the order and removes the plugin from the list)
        current_plugin_order = self.settings.getSetting("pluginOrder")[:]
        if self.loader.watcher:
            self.loader.watcher.disabled = True

        # Check if the file is a local file or a URL
        if artifact.startswith("file://"):
            logger.info(f"Installing {name} from local ZIP file (Version: {version})")
            await self.loader.ws.emit("loader/plugin_download_info", 10, "Store.download_progress_info.open_zip")
            with open(eternal_install.local_artifact_path(artifact), "rb") as local_zip:
                res_zip = BytesIO(local_zip.read())
        else:
            logger.info(f"Installing {name} from URL (Version: {version})")
            await self.loader.ws.emit("loader/plugin_download_info", 10, "Store.download_progress_info.download_zip")

            async with ClientSession() as client:
                logger.debug(f"Fetching {artifact}")
                res = await client.get(artifact, ssl=get_ssl_context())
                #TODO track progress of this download in chunks like with decky updates
                #TODO but squish with min 15 and max 75
                if res.status == 200:
                    logger.debug("Got 200. Reading...")
                    data = await res.read()
                    logger.debug(f"Read {len(data)} bytes")
                    res_zip = BytesIO(data)
                else:
                    logger.fatal(f"Could not fetch from URL. {await res.text()}")

            await self.loader.ws.emit("loader/plugin_download_info", 70, "Store.download_progress_info.increment_count")
            storeUrl = ""
            match self.settings.getSetting("store", 0):
                case 0: storeUrl = "https://plugins.deckbrew.xyz/plugins" # default
                case 1: storeUrl = "https://testing.deckbrew.xyz/plugins" # testing
                case 2: storeUrl = self.settings.getSetting("store-url", "https://plugins.deckbrew.xyz/plugins")  # custom
                case _: storeUrl = "https://plugins.deckbrew.xyz/plugins"
            storeUrl = eternal_policy.store_url(self.settings) or storeUrl
            logger.info(f"Incrementing installs for {name} from URL {storeUrl} (version {version})")
            try:
                async with ClientSession() as client:
                    res = await client.post(storeUrl+f"/{name}/versions/{version}/increment?isUpdate={isInstalled}", headers={
                        "X-Decky-Version": get_loader_version()
                    }, ssl=get_ssl_context())
                    if res.status != 200:
                        logger.error(f"Server did not accept install count increment request. code: {res.status}")
            except Exception as e:
                # Eternal-Gauntlet: an unreachable counter must not fail the install.
                logger.error(f"Install count increment failed: {e}")

        await self.loader.ws.emit("loader/plugin_download_info", 75, "Store.download_progress_info.parse_zip")
        if res_zip is None:
            raise eternal_install.InstallError(f"Could not fetch {artifact}")

        # Extract into the staging folder and validate; plugins/ is not touched yet.
        staged = eternal_install.stage(res_zip, hash, self.plugin_path)
        try:
            if version == "dev":
                name = staged.name
                logger.info(f"Extracted plugin name from plugin.json: {name}")
            elif staged.name != name:
                raise eternal_install.InstallError(f"plugin.json names the plugin {staged.name!r}, expected {name!r}")
            previous_folder = self.find_plugin_folder(name)
            isInstalled = previous_folder is not None
            await self.loader.ws.emit("loader/plugin_download_info", 80, "Store.download_progress_info.download_remote")
            if not await self._download_remote_binaries_for_plugin_with_name(staged.staged_dir):
                raise eternal_install.InstallError("Could not download remote binaries")
            if not self.set_plugin_dir_permissions(staged.staged_dir):
                raise eternal_install.InstallError("Could not set the plugin folder's permissions")
        except BaseException:
            staged.discard()
            raise

        # Stop the running version. Upstream uninstalled it here, which also ran its _uninstall and
        # cleared its hidden/frozen/disabled/order settings; an update keeps them.
        if isInstalled:
            await self.loader.ws.emit("loader/plugin_download_info", 85, "Store.download_progress_info.uninstalling_previous")
        if name in self.plugins:
            await self.loader.ws.emit("loader/unload_plugin", name)
            await self.plugins[name].stop()
            self.plugins.pop(name, None)

        await self.loader.ws.emit("loader/plugin_download_info", 90, "Store.download_progress_info.installing_plugin")
        try:
            plugin_folder = eternal_install.commit(staged, self.plugin_path, previous_folder)
        except eternal_install.InstallError:
            if previous_folder and path.isdir(path.join(self.plugin_path, previous_folder)):
                logger.info(f"Restarting the previous version of {name}")
                await self.loader.import_plugin(path.join(self.plugin_path, previous_folder, "main.py"), previous_folder)
            raise
        plugin_dir = path.join(self.plugin_path, plugin_folder)
        logger.info(f"Installed {name} (Version: {version})")
        await sleep(1)
        if not isInstalled:
            current_plugin_order = self.settings.getSetting("pluginOrder", [])
            if name not in current_plugin_order:
                current_plugin_order.append(name)
                self.settings.setSetting("pluginOrder", current_plugin_order)
                logger.debug("Plugin %s was added to the pluginOrder setting", name)
        await self.loader.import_plugin(path.join(plugin_dir, "main.py"), plugin_folder)
        eternal_failures.clear(name, "install")

    async def request_plugin_install(self, artifact: str, name: str, version: str, hash: str, install_type: PluginInstallType):
        request_id = str(time())
        self.install_requests[request_id] = PluginInstallContext(artifact, name, version, hash)

        await self.loader.ws.emit("loader/add_plugin_install_prompt", name, version, request_id, hash, install_type)

    async def request_multiple_plugin_installs(self, requests: List[PluginInstallRequest]):
        request_id = str(time())
        self.install_requests[request_id] = [PluginInstallContext(req['artifact'], req['name'], req['version'], req['hash']) for req in requests]

        await self.loader.ws.emit("loader/add_multiple_plugins_install_prompt", request_id, requests)

    async def confirm_plugin_install(self, request_id: str):
        requestOrRequests = self.install_requests.pop(request_id)
        if isinstance(requestOrRequests, list):
            [await self._install(req.artifact, req.name, req.version, req.hash) for req in requestOrRequests]
        else:
            await self._install(requestOrRequests.artifact, requestOrRequests.name, requestOrRequests.version, requestOrRequests.hash)

    def cancel_plugin_install(self, request_id: str):
        self.install_requests.pop(request_id)

    def cleanup_plugin_settings(self, name: str):
        """Removes any settings related to a plugin. Propably called when a plugin is uninstalled.

        Args:
            name (string): The name of the plugin
        """
        frozen_plugins = self.settings.getSetting("frozenPlugins", [])
        if name in frozen_plugins:
            frozen_plugins.remove(name)
            self.settings.setSetting("frozenPlugins", frozen_plugins)

        hidden_plugins = self.settings.getSetting("hiddenPlugins", [])
        if name in hidden_plugins:
            hidden_plugins.remove(name)
            self.settings.setSetting("hiddenPlugins", hidden_plugins)

        plugin_order = self.settings.getSetting("pluginOrder", [])

        if name in plugin_order:
            plugin_order.remove(name)
            self.settings.setSetting("pluginOrder", plugin_order)
            
        disabled_plugins: List[str] = self.settings.getSetting("disabled_plugins", [])
        if name in disabled_plugins:
            disabled_plugins.remove(name)
            self.settings.setSetting("disabled_plugins", disabled_plugins)

        logger.debug("Removed any settings for plugin %s", name)
