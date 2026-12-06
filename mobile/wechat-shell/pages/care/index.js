const { careUrl } = require('../../utils/url');

Page({
  data: { src: '', failed: false },
  onLoad(options) {
    this.initialUrl = careUrl(options);
    this.setData({ src: this.initialUrl });
    wx.hideShareMenu();
  },
  onError() {
    // Never log a clinical URL, phone, token or the raw platform event.
    this.setData({ failed: true, src: '' });
  },
  retry() { this.setData({ failed: false, src: this.initialUrl }); }
});
